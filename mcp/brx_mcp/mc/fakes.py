"""Shape-correct fakes for the lanes M-MC depends on (README §5 rule 3): FakeCompiler,
FakeNet (in-memory NetServer you can drive from tests / the --demo driver), FakeArmory."""
from __future__ import annotations

from types import SimpleNamespace
import asyncio
import random
import secrets
import time
from collections.abc import Mapping
from typing import Callable

from ..gameconfig import GSET_T2_SAFE
from ..protocol import PANIC_SEQUENCE
from .compile import HEADSET_ALERT_BRIGHTNESS, base_cues, kill_line, SPAWN_PROTECT_OFF, SPAWN_PROTECT_ON, TRIGGER_HELD, TRIGGER_LIVE, check_capture_row_fn, check_volume, head_volume, life_frames, respawn_settings, shield_frame   # one volume policy for the real and the fake paths
from . import presentation as _pres
from .net import REORDER_WINDOW, _key_eq
from . import frames as _frames        # A36: a fake gun answers from the head it was actually sent
from .types import (ArmoryRecord, FrameBundle, RespawnProfile, GameConfig, PerkView, Player, ScanRow, Team, VoiceOption, Weapon, WeaponView,
                    MAX_PLAYERS)

_WEAPONS = [  # (weapon_id, name, cls, clip, mags, reload_s, dmg, rpm, rng)
    ("assault_rifle", "Assault Rifle", "AR", 32, 12, 1.4, 55, 85, 55),
    ("burst_rifle", "Burst Rifle", "AR", 36, 6, 1.7, 65, 70, 80),
    ("sniper_rifle", "Sniper Rifle", "SNIPER", 4, 6, 1.7, 90, 20, 100),
    ("shotgun", "Shotgun", "SHOTGUN", 6, 4, 0.4, 85, 25, 25),
    ("smg", "SMG", "SMG", 72, 4, 2.5, 35, 95, 40),
    ("amr", "AMR", "SNIPER", 14, 4, 1.4, 85, 55, 85),
    ("energy_launcher", "Energy Launcher", "HEAVY", 1, 6, 1.4, 100, 10, 55),
    ("rail_gun", "Rail Gun", "HEAVY", 1, 6, 2.4, 100, 10, 85),
    ("rocket_launcher", "Rocket Launcher", "HEAVY", 2, 4, 1.2, 100, 12, 60),
    ("laser_cannon", "Laser Cannon", "HEAVY", 4, 2, 2.0, 95, 18, 85),
    ("charge_rifle", "Charge Rifle", "LMG", 100, 2, 2.5, 80, 60, 60),
    ("bolt_rifle", "Bolt Rifle", "AR", 18, 10, 2.0, 60, 50, 65),
    ("plasma_sniper", "Plasma Sniper", "SNIPER", 10, 8, 2.0, 85, 30, 90),
    ("force_rifle", "Force Rifle", "AR", 36, 4, 1.7, 55, 75, 60),
    ("stinger", "Stinger", "AR", 18, 4, 1.7, 80, 45, 70),
    ("energy_rifle", "Energy Rifle", "LMG", 300, 2, 2.4, 40, 90, 50),
    ("suppressor", "Suppressor", "SMG", 48, 6, 2.0, 75, 65, 55),
    ("ion_sniper", "Ion Sniper", "SNIPER", 2, 6, 2.0, 85, 15, 90),
]


# A10 policy tags for the fake catalog (mirrors weapons.json: heavy = the power guns, sniper = the long guns)
_HEAVY = {"energy_launcher", "rail_gun", "rocket_launcher", "laser_cannon", "ion_sniper"}
_SNIPER = {"sniper_rifle", "plasma_sniper", "ion_sniper", "amr"}
# `weapon_class` (2026-09-17, mirrors weapons.json `class`): ballistic reloads, energy overheats/charges.
_ENERGY = {"charge_rifle", "energy_rifle", "rail_gun", "laser_cannon", "plasma_sniper", "ion_sniper", "energy_launcher"}


def _weapon_class(wid: str) -> str:
    return "energy" if wid in _ENERGY else "ballistic"


def _tags(wid: str, cls: str) -> list[str]:
    t = [cls.lower()]
    if wid in _HEAVY:
        t.append("heavy")
    if wid in _SNIPER:
        t.append("sniper")
    return t


def weapon_views() -> list[WeaponView]:
    """The demo/fallback catalog. Ranked `bars` are added the same way the real one gets them — without
    that, whenever `/api/weapons` fell back to this list the UI reverted to reading raw `dmg` and showed
    exactly the near-empty meters the ranked bars exist to replace (review finding, 2026-08-31)."""
    from .views import weapon_views as rank
    rows: list[Weapon] = [{"weapon_id": w[0], "name": w[1], "cls": w[2], "weapon_class": _weapon_class(w[0]), "weap_frame": "",
             "stats": {"mag": w[3], "reserve": w[3] * w[4], "reload_ms": int(w[5] * 1000),
                       "dmg": w[6], "rof": w[7], "rng": w[8],
                       "htk": max(1, round(13 * 55 / max(w[6], 1)))},
             "verified": w[0] in ("assault_rifle", "charge_rifle"),
             "tags": _tags(w[0], w[2]), "role": w[2].lower()} for w in _WEAPONS]
    out = rank(rows)
    for v, w in zip(out, _WEAPONS):
        v["mags"] = w[4]          # the demo list expresses reserve as a MAG COUNT; keep that field
    return out


class _FakeCatalog:
    """Candidate 9 (Opus r1): the fake's catalogue answers what Session asks exactly as its old missing-attribute
    fallbacks did: magazines from the real catalogue (powerups always fell back to it), no named rows, and the fake's
    own weapon list as the app requirements."""

    def __init__(self, compiler: "FakeCompiler"):
        self._compiler = compiler

    def spawn_ammo(self, weapon_id: str, mods: dict | None = None) -> tuple[int, int]:
        from .compile import WeaponCatalog
        return WeaponCatalog().spawn_ammo(weapon_id, mods)

    def row(self, weapon_id: str) -> dict | None:
        return None

    def app_requirements(self) -> list[dict]:
        return [dict(w) for w in self._compiler.weapon_catalog()]


class FakeCompiler:
    """Trivial but shape-correct: $PSET carries player_num, head has no $SPAWN, spawn has one."""

    def __init__(self, bench_volume: int | None = None, capture_row_fn: int | None = None,
                 distinct_weapon_cells: bool = False) -> None:
        self.bench_volume = None if bench_volume is None else check_volume(bench_volume)   # `--bench-volume`, as Compiler
        # F312 `--bench-capture-row`, validated as Compiler does; the fake ships no $SIR, so it changes nothing here.
        self.capture_row_fn = None if capture_row_fn is None else check_capture_row_fn(capture_row_fn)
        self.distinct_weapon_cells = bool(distinct_weapon_cells)   # F315, as Compiler (the fake ships no $SIR and moves no cell)
        self.catalog = _FakeCatalog(self)


    # Candidate 9: the members Session used to reach with getattr, each answering as its old missing-attribute fallback
    # did, so a fake session behaves exactly as before (Opus r1: inheriting the real Compiler gave fake sessions real
    # hit plans and perk numbers, and emptied the Protocol check).
    def head_volume(self, config) -> int:
        """As Compiler.head_volume: the bench volume when set, else the K8 knob, else the venue volume."""
        return head_volume(config) if self.bench_volume is None else self.bench_volume

    def voice_preview(self, voice: str, slots: dict | None = None) -> str | None:
        return self.cues(voice, slots).get("kill")

    def voice_pick_preview(self, voice: str, slots: dict | None = None, rng=None, turn: int = 0) -> str | None:
        return self.voice_preview(voice, slots)

    def hit_plan(self, roster: list, rekey: bool = False) -> None:
        return None

    def plan_gaps(self, plan: object, player: dict) -> list[str]:
        return []

    def perk_effects_resolved(self, config: dict, player: dict) -> None:
        return None
    def compile(self, config: GameConfig, player: Player, teams: list[Team], roll=None,
                plan=None) -> FrameBundle:
        tid = next((t["tid"] for t in teams if t["team_id"] == player.get("team_id")), 0)
        hp, ar = config["health"]["max_hp"], config["health"]["max_armor"]
        weapons = [w["weapon_id"] for w in player["loadout"]["weapons"]] or ["assault_rifle"]
        head = [f"$VOL,{self.head_volume(config)},0,*", "$CLEAR,*", "$START,*",
                f"$GSET,{1 if config['mode'] == 'ffa' else 0},{GSET_T2_SAFE},1,0,1,0,0,1,*",  # t7 (crit_modifier) 0: the GameConfig default (2026-09-17)
                f"$PSET,{player['player_num']},0,{hp},{ar},{ar},50,,H44,JAD,V33,V3I,V3C,V3G,V3E,V37,H06,H55,H13,H21,H02,U15,W71,,*"]
        head += [f"$WEAP,{i},<{w}>,*" for i, w in enumerate(weapons[:2])] + ["$WEAP,4,<melee>,*"]
        # F121/A23: this class was once a runtime fallback that could reach a real tagger (MC no longer selects it,
        # DRY review H1), so it stays spawn-protected
        # like the real compiler -- fn 28 pregame (registers a `$HIR`, moves no pool, no player feedback),
        # `$TMP` t8 = -100 right after `$SPAWN` in spawn and revive (F121 rebuild), and the damage row as the
        # `sir_pool` take the node writes in front of `spawn_protect_off`. It still satisfies F11 either way:
        # rows are PRESENT after the `$CLEAR`, which is what makes a gun hittable at all.
        # Bench 2026-09-16: the head holds the trigger; spawn and revive map it (compile.TRIGGER_HELD).
        sir_protected = ["$SIR,0,0,,28,0,0,1,,*"]
        head += [*sir_protected, TRIGGER_HELD, f"$TID,{tid},*"]
        sir_live = ["$SIR,0,0,,1,0,0,1,,*"]
        ammo = [f"$AMMO,{i},36,108,1,*" for i in range(len(weapons[:2]))]
        # 2026-09-19 respawn profiles, built by the real compiler's helpers (no headset team repaint here).
        protect_ms, trigger_ms, station_ms = respawn_settings(config.get("respawn"))
        shield_on = shield_frame(station_ms, bool(config.get("night"))) if station_ms else ""
        respawn_profile: RespawnProfile = {"protect_ms": protect_ms, "trigger_ms": trigger_ms, "station_protect_ms": station_ms,
                           "spawn": life_frames(tid, ammo, [], protect_ms > 0, False, lead=["$PLAYX,0,*"]),
                           "revive": life_frames(tid, ammo, [], protect_ms > 0, False),
                           "revive_station": life_frames(tid, ammo, [], station_ms > 0, True, shield_on),
                           "trigger_live": TRIGGER_LIVE, "shield_on": shield_on,
                           "shield_off": "$HLED,9,0,,,10,,*" if shield_on else ""}
        return {"config_id": config["config_id"], "player_id": player["player_id"], "head": head,
                "respawn_profile": respawn_profile,
                "spawn": ["$PLAYX,0,*", "$SPAWN,,*", SPAWN_PROTECT_ON, f"$TID,{tid},*", *ammo, TRIGGER_LIVE],
                "revive": ["$SPAWN,,*", SPAWN_PROTECT_ON, f"$TID,{tid},*", *ammo, TRIGGER_LIVE],
                "spawn_protect_off": SPAWN_PROTECT_OFF,
                "sir_pool": [sir_live],
                "end": ["$SPAWN,,*", "$PLAYX,0,*", "$STOP,*", "$CLEAR,*", "$HLOOP,0,0,*", "$HLED,0,0,0,0,0,0,*"],
                "panic": list(PANIC_SEQUENCE),   # the one source (protocol.py), as compile.py reads it
                "team_flip": {str(t["tid"]): [f"$TID,{t['tid']},*"] for t in teams if t["tid"] != tid},
                "cues": self.cues(player.get("voice", "male"), night=bool(config.get("night")))}

    def tutorial_frames(self, weapon: Weapon, environment: str, silent: bool = False,
                        config: Mapping[str, object] | None = None) -> list[str]:
        # ⚠️ The `$SIR` row is NOT decoration. `$CLEAR` wipes the `$SIR` table and a gun with no rows
        # silently ignores EVERY hit while reporting alive and healthy (F11, bench-proven 2026-09-02).
        # This class was once a runtime fallback (`mc/__main__.py` no longer selects it, DRY review H1); it
        # keeps the row anyway, because without it a bundle that reached a real tagger would leave that
        # player unhittable for the match. `test_clear_safety` now enumerates this file.
        return [f"$VOL,{self.head_volume(config or {'environment': environment})},0,*", "$CLEAR,*", f"$GSET,0,{GSET_T2_SAFE},1,0,1,0,0,1,*",   # t7 (crit_modifier) 0: the GameConfig default (2026-09-17)
                "$PSET,0,0,45,70,70,50,,H44,JAD,V33,V3I,V3C,V3G,V3E,V37,H06,H55,H13,H21,H02,U15,W71,,*",
                "$SIR,0,0,,1,0,0,1,,*",
                f"$WEAP,0,<{weapon['weapon_id']}>,*", "$SPAWN,,*", "$PLAYX,0,*", "$AMMO,0,36,108,1,*", "$BMAP,0,0,,,,,*"]

    def cues(self, voice: str, slots: dict | None = None, night: bool = False) -> dict[str, str]:   # A15: slots, night as the real compiler
        # A6.3: cues are pre-composed $PLAY frames the node writes verbatim. D4 (2026-10-03): derived, never copied:
        # the real compiler's base table plus the three event frames a fallback game needs, from `presentation.EVENTS`.
        # This class was once a runtime fallback (MC no longer selects it, DRY review H1); a hand copy here once played
        # the VICTORY sting to everyone at the whistle (2026-09-07).
        kill = kill_line(voice)
        ev = {k: _pres.play_frame(_pres.EVENTS[k]["sound"], kill, _pres.EVENTS[k].get("slot")) for k in ("kill", "game_over", "victory")}
        ev["hurt"] = _pres.play_frame(_pres.EVENTS["low_health"]["sound"], kill, _pres.EVENTS["low_health"].get("slot"))   # as compile(): the profile's low_health is the hurt cue
        return {**base_cues(night), **{k: v for k, v in ev.items() if v}}

    def validate(self, config: GameConfig, roster: list[Player], opts: dict | None = None) -> dict:
        errors, warnings = [], []
        opts = opts or {}
        # A28.4: the same two opts the real compiler reads — `venue_coverage` (asserted) unlocks
        # time_limit_s, `coverage` (derived from backhaul) only clears the frag warning.
        asserted = opts.get("venue_coverage") == "full"
        covered = asserted or opts.get("coverage") == "full"
        if not config.get("time_limit_s") and not asserted:
            errors.append("time_limit_s is required on the phone path")
        scoring = config.get("scoring", {})
        if (scoring.get("frag_limit") and scoring.get("win_by") in (None, "", "kills") and not covered):
            warnings.append("frag_limit only ends the match for nodes in coverage; everyone stops at time_limit_s")
        nums = [p["player_num"] for p in roster]
        if len(set(nums)) != len(nums):
            errors.append("player_num must be unique")
        if any(n < 1 or n > MAX_PLAYERS for n in nums):
            errors.append(f"player_num must be 1..{MAX_PLAYERS}")
        tids = [t["tid"] for t in config.get("teams", [])]
        if len(set(tids)) != len(tids):
            errors.append("duplicate team tid")
        if config.get("mode") == "ffa" and len(config.get("teams", [])) != 1:
            errors.append("ffa needs exactly one team")
        if config.get("mode") == "lms" and config.get("respawn", {}).get("type") == "auto":
            errors.append("lms cannot use auto respawn")
        known = {w[0] for w in _WEAPONS}
        for p in roster:
            for w in p["loadout"]["weapons"]:
                if w["weapon_id"] not in known:
                    errors.append(f"unknown weapon_id {w['weapon_id']}")
        return {"ok": not errors, "errors": errors, "warnings": warnings}

    def weapon_catalog(self) -> list[Weapon]:
        return [{"weapon_id": w[0], "name": w[1], "cls": w[2], "weapon_class": _weapon_class(w[0]),
                 "stats": {"dmg": w[6], "mag": w[3], "reserve": w[3] * w[4], "rof": w[7], "reload_ms": int(w[5] * 1000),
                           "htk": max(1, round(13 * 55 / max(w[6], 1)))},   # fake: AR bar 55 → 13 hits, scaled
                 "weap_frame": f"$WEAP,<slot>,<{w[0]}>,*", "verified": w[0] in ("assault_rifle", "charge_rifle"),
                 "tags": _tags(w[0], w[2]), "role": w[2].lower()}
                for w in _WEAPONS]

    def voice_options(self) -> list[VoiceOption]:
        return []

    def perk_effects(self, player: Player | None) -> dict:
        """Return the selected perk's effects, matching the real compiler's seam."""
        pid = ((player or {}).get("loadout") or {}).get("perk")
        if not pid:
            return {}
        from .perks import default_perks
        return default_perks().effects(pid)

    def perk_catalog(self) -> list[PerkView]:
        """A10: the REAL perks.json rows — static data, no hardware, safe for the fake."""
        from .perks import default_perks
        return default_perks().all()

    def perk_block_reason(self, perk_id: str | None, primary: str | None, secondary: str | None = None,
                          preset: str | None = None) -> str | None:
        """F551: the fake's demo weapons carry no Armour Piercing prices; it refuses nothing."""
        return None

def fake_app_ver() -> str:
    """A29: a version a fake node can honestly report — the shipped RELEASE when that is a build this MC
    is compatible with, else the bottom of MC's own tier. Never a literal: a hardcoded string here goes
    stale the day `APP_MAJOR`/`APP_MINOR` moves, and the whole suite then runs on an incompatible phone."""
    from .state import release_app_version
    from .types import APP_MAJOR, APP_MINOR, compatible
    rel = release_app_version()
    if rel and compatible(rel):
        return rel
    return f"{APP_MAJOR}.{APP_MINOR}.0"


_LIVE = object()   # FakeNet's stand-in for a live socket in its node table


class FakeNet:
    """In-memory NetServer. Tests call the simulate_* helpers; pushes are recorded in .pushed.

    It has no clock: records go stale only through simulate_stale or evict, never through elapsed time.
    """

    def __init__(self):
        self._hydrate = None
        self._cb = {"node": [], "event": [], "status": [], "msg": [], "stale": [], "return": [], "gone": [], "clock": []}
        self.pushed: list[tuple[str | None, str, dict]] = []
        self.rejected: list[tuple[str, str]] = []  # node_id and reason for each A8 gate refusal
        self.undelivered: set[int] = set()      # id() of each recorded push body that had no live socket
        # The node ids with a live socket, so `broadcast` can answer with a COUNT as the real server
        # does. A hello opens one, `simulate_disconnect` closes it.
        self._seen: set[str] = set()
        # The node table, shaped like net.py's NodeRecord where Session reads it: `ws` is set while the socket is
        # live and None after a disconnect (the record survives, as it does in the real server). `seq_hi` is the
        # highest seq a simulated event carried (0 on a fresh process, as in net.py); `node_key` and `fresh` drive
        # the A8 keyless-hello rule (F506).
        self.nodes: dict[str, SimpleNamespace] = {}
        self._retain = None
        self._resolve_gun = None
        self.host, self.port, self.ws_path = "0.0.0.0", 0, "/ws"
        self.session_id = "fake-session"
        self.join_secret, self._pub, self._armed = "", None, False       # A28.2

    # NetServer surface
    def start(self, host: str, port: int, ws_path: str = "/ws",
              *, advertise_host: str | None = None) -> None:
        self.host, self.port, self.ws_path = host, port, ws_path
    def join_info(self) -> dict:
        url = f"ws://{self.host}:{self.port}{self.ws_path}"
        return {"url": url, "session_id": self.session_id, "qr": url}
    def set_join(self, *, secret: str | None = None, pub: str | None = None,
                 armed: bool | object | None = None) -> None:
        if secret is not None:
            self.join_secret = str(secret)
        self._pub = pub or None
        if armed is not None:
            self._armed = armed          # bool OR callable, exactly as NetServer takes it
    def gate_armed(self) -> bool:
        return bool(self._armed() if callable(self._armed) else self._armed)
    def join_body(self) -> dict:
        return {"pub": self._pub, "secret": self.join_secret}
    def hydrate(self, cb): self._hydrate = cb
    def retain(self, cb): self._retain = cb
    def resolve_gun(self, cb): self._resolve_gun = cb
    def on_node(self, cb): self._cb["node"].append(cb)
    def on_event(self, cb): self._cb["event"].append(cb)
    def on_batch(self, cb): self._cb.setdefault("batch", []).append(cb)
    def on_status(self, cb): self._cb["status"].append(cb)
    def on_node_message(self, cb): self._cb["msg"].append(cb)
    def on_stale(self, cb): self._cb["stale"].append(cb)
    def on_return(self, cb): self._cb["return"].append(cb)
    def on_disconnect(self, cb): self._cb["gone"].append(cb)
    def on_clock(self, cb): self._cb["clock"].append(cb)
    # Returns what the real `net.push` returns: True for a node with a live socket, False for one without (never
    # said hello, or disconnected, F506). The push is recorded either way, so a test can still see what MC tried;
    # `undelivered` marks the ones that failed, and DemoDriver never answers those.
    def push(self, node_id: str, kind: str, body: dict) -> bool:
        self.pushed.append((node_id, kind, body))
        if node_id not in self._seen:
            self.undelivered.add(id(body))      # the body stays alive in `pushed`, so its id stays unique
            return False
        return True
    # ...and `broadcast` answers with the NUMBER of live sockets it reached, as `net.broadcast` does
    # (`tests/test_mc_net.py` asserts that count against the real server). It returned None -- the same
    # shape as the `push` defect above -- so a caller reading the count to mean "this reached N nodes"
    # measures nothing against a fake that had in fact reached the whole field.
    def broadcast(self, kind: str, body: dict) -> int:
        self.pushed.append((None, kind, body))
        return len(self._seen)

    def _hello_gate(self, node_id: str, node_type: str, node_key: str | None, seq_next: int | None,
                    gun_name: str = "", gun_tail: str = "") -> SimpleNamespace | None:
        """net.py `_hello_gate` for the rules Session can see (F506): a hello without the record's key is refused while
        the record is fresh, connected or not (A8), and a stale record taken without it gets a new key. `node_key=None`
        is a phone that kept its storage: it presents the key its last welcome gave it. A `seq_next` at or below the
        record's `seq_hi` is a storage reset, which the node callback reports as `seq_reset` (F474)."""
        rec = self.nodes.get(node_id)
        if rec is None:
            rec = SimpleNamespace(node_id=node_id, node_type=node_type, ws=None, seq_hi=0, seq_reset=False,
                                  node_key=secrets.token_urlsafe(9), fresh=True, applied=set(),
                                  gun_name=None, gun_tail=None, player_id=None, displaced_keys=set())
        elif node_key is not None and not _key_eq(node_key, rec.node_key):
            if rec.fresh:
                self.rejected.append((node_id, "node in use"))
                return None
            if rec.ws is None:
                rec.node_key = secrets.token_urlsafe(9)     # a stale live socket is taken over with its key kept
        presented_key = node_key if node_key is not None else (self.nodes[node_id].node_key if node_id in self.nodes else "")
        if (gun_name or gun_tail) and not self._claim_gun(rec, presented_key, gun_name, gun_tail):
            self.rejected.append((node_id, "gun in use"))
            return None
        if seq_next is None:
            seq_next = rec.seq_hi + 1
        if seq_next <= rec.seq_hi:
            rec.seq_reset = True
        rec.node_type, rec.ws, rec.fresh = node_type, _LIVE, True
        if node_type == "utility":
            rec.player_id = None
        self.nodes[node_id] = rec
        self._seen.add(node_id)                 # a hello is a live socket: `broadcast` counts it
        return rec

    def _claim_gun(self, rec: SimpleNamespace, presented_key: str, gun_name: str, gun_tail: str) -> bool:
        """Mirror net.py's gun holder check before a hello reaches Session."""
        pid = None
        if self._resolve_gun is not None and (gun_name or gun_tail):
            try:
                pid = self._resolve_gun(gun_name, gun_tail)
            except Exception:
                pid = None
        for other in self.nodes.values():
            if other is rec or not ((gun_name and other.gun_name == gun_name) or
                                    (pid and other.player_id == pid)):
                continue
            if other.fresh and not _key_eq(presented_key, other.node_key):
                return False
            proven = _key_eq(presented_key, other.node_key)
            returning = bool(presented_key) and any(_key_eq(presented_key, k) for k in other.displaced_keys)
            if not (proven or returning):
                rec.displaced_keys.add(other.node_key)
                rec.displaced_keys |= other.displaced_keys
                rec.displaced_keys.discard(rec.node_key)
            if other.ws is not None:
                self.simulate_disconnect(other.node_id)
        return True

    def _node_info(self, rec: SimpleNamespace, *, prior_utility_node_id: str | None = None,
                   bind: bool = False) -> dict:
        """Build the node callback from the retained record, as net.py `_fire_node` does."""
        info = {"node_id": rec.node_id, "node_type": rec.node_type, "app_ver": rec.app_ver,
                "seq_hi": rec.seq_hi}
        if prior_utility_node_id:
            info["prior_utility_node_id"] = prior_utility_node_id
        if rec.seq_reset:
            info["seq_reset"] = True
            rec.seq_reset = False
        if bind:
            info["bind"] = True
        if getattr(rec, "via", None):
            info["reach"] = rec.via
        if getattr(rec, "via_claimed", None):
            info["reach_claimed"] = rec.via_claimed
        if rec.gun_name:
            info["gun_name"] = rec.gun_name
        if rec.gun_tail:
            info["gun_tail"] = rec.gun_tail
        if rec.player_id:
            info["player_id"] = rec.player_id
        return info

    def _set_player(self, rec: SimpleNamespace, pid: str | None) -> None:
        """Keep only one record for a player, as NetServer._set_player does."""
        if pid is None:
            return
        rec.player_id = pid
        for other in self.nodes.values():
            if other is not rec and other.player_id == pid:
                other.player_id = None

    # simulation helpers (what a node would cause)
    def simulate_hello(self, node_id: str, gun_name: str, node_type: str = "phone", fw: str | None = "v4.32",
                       app_ver: str | None = None, platform: str = "android", via: str | None = None,
                       prior_utility_node_id: str | None = None, node_key: str | None = None,
                       seq_next: int | None = None, gun_tail: str | None = None, device: str | None = None,
                       pending: object = None) -> dict | None:
        """A phone's hello. Returns Session's welcome node, or None when net.py would refuse the hello (`_hello_gate`):
        pass `node_key=""` for a phone that lost its storage, and `seq_next` for one whose seq counter restarted."""
        tail = gun_tail if gun_tail is not None else (gun_name.rsplit("-", 1)[-1] if "-" in gun_name else "")
        rec = self._hello_gate(node_id, node_type, node_key, seq_next, gun_name, tail)
        if rec is None:
            return None
        # A29: the fake reports a REAL semver, because MC now reads one (the old literal `"fake"` parsed as nothing
        # and every fake node carried an "APP VERSION UNKNOWN" amber). `fake_app_ver()` tracks APP_MAJOR/APP_MINOR.
        # A28.3: `via` is MC's own stamp off the socket in the real server; the fake mirrors it as `reach`.
        rec.gun_name, rec.gun_tail = gun_name or rec.gun_name, tail or rec.gun_tail
        rec.via = via or "lan"
        rec.via_claimed = via if via in ("lan", "backhaul") else None
        av = app_ver or fake_app_ver()
        rec.app_ver = av
        hello = {"node_id": node_id, "node_type": node_type, "app_ver": av, "platform": platform, **({"device": device} if device else {}),
                 "seq_next": seq_next if seq_next is not None else rec.seq_hi + 1,
                 "gun": {"name": gun_name, "tail": tail, "fw": fw}}
        if via:
            hello["via"] = via
        if pending is not None:
            hello["pending"] = pending
        if prior_utility_node_id:
            hello["prior_utility_node_id"] = prior_utility_node_id
        node = self._hydrate(hello) if self._hydrate else None
        if isinstance(node, dict) and isinstance(node.get("player"), dict):
            self._set_player(rec, node["player"].get("player_id"))
        if prior_utility_node_id:
            # The real NetServer adds this only after proving the old utility node's takeover key, and drops the old record.
            self.nodes.pop(prior_utility_node_id, None)
            self._seen.discard(prior_utility_node_id)
        info = self._node_info(rec, prior_utility_node_id=prior_utility_node_id)
        for cb in self._cb["node"]:
            pid = cb(info)
            if isinstance(pid, str):
                self._set_player(rec, pid)
        return node
    def simulate_utility_hello(self, node_id: str, app_ver: str = "utility", platform: str | None = None,
                               node_key: str | None = None) -> dict | None:
        """A13.5: a station phone's hello -- `node_type: "utility"`, no gun (utility.js `connectMc`). The same A8 key
        rule as `simulate_hello` applies (net.py's gate does not look at the node type)."""
        rec = self._hello_gate(node_id, "utility", node_key, None)
        if rec is None:
            return None
        rec.app_ver = app_ver
        rec.via, rec.via_claimed = "lan", None
        hello = {"node_id": node_id, "node_type": "utility", "app_ver": app_ver, "seq_next": rec.seq_hi + 1}
        if platform:
            hello["platform"] = platform        # A29: `_hydrate` notes it; the ITEMS card names the device by it
        node = self._hydrate(hello) if self._hydrate else None
        info = self._node_info(rec)
        for cb in self._cb["node"]:
            cb(info)
        return node

    def simulate_bind(self, node_id: str, gun_name: str, player_id: str | None = None,
                      gun_tail: str | None = None) -> dict | None:
        """Deliver a bind from a live node. The client player_id is ignored, as in NetServer."""
        rec = self.nodes.get(node_id)
        if rec is None or rec.ws is None:
            return None
        # `gun_tail` is a required bind field on the wire (net.py drops a bind without it as malformed), so a real bind
        # always carries one; with no argument the fake sends the tail a phone would, the end of the gun name.
        tail = gun_tail if gun_tail is not None else gun_name.rsplit("-", 1)[-1]
        if gun_name or tail:
            if not self._claim_gun(rec, rec.node_key, gun_name, tail):
                self.rejected.append((node_id, "gun in use"))
                self.simulate_disconnect(node_id)
                return None
        rec.gun_name, rec.gun_tail = gun_name or rec.gun_name, tail or rec.gun_tail
        info = self._node_info(rec, bind=True)
        for cb in self._cb["node"]:
            pid = cb(info)
            if isinstance(pid, str):
                self._set_player(rec, pid)
        return info
    def simulate_status(self, node_id: str, body: dict, t_recv: int, t: int | None = None):
        """`t` is the envelope's own stamp: the real server samples the clock drift (F474) from it."""
        self._heard(node_id)
        if t is not None:
            for cb in self._cb["clock"]: cb(node_id, t, t_recv, "status")
        for cb in self._cb["status"]: cb(node_id, body, t_recv)
    def simulate_time_req(self, node_id: str, t: int, t_recv: int):
        for cb in self._cb["clock"]: cb(node_id, t, t_recv, "time_req")
    def _heard(self, node_id: str, seq: object = None) -> None:
        """net.py `_touch`: a frame makes the record fresh again. Only a live socket carries frames, so a record with
        none (disconnected or evicted) stays as it is. `seq` is a stored fact's seq: `_ingest` raises `seq_hi` to it."""
        rec = self.nodes.get(node_id)
        if rec is None or rec.ws is None:
            return
        rec.fresh = True
        if isinstance(seq, int) and not isinstance(seq, bool) and seq > rec.seq_hi:
            rec.seq_hi = seq
    def _replay(self, node_id: str, seq: object) -> bool:
        """net.py `_ingest`'s dedup: a seq already applied, or one older than the reorder window, never reaches
        Session. The fake models no refused-fact holes (F513), so it has no lost seqs either."""
        rec = self.nodes.get(node_id)
        if rec is None or not isinstance(seq, int) or isinstance(seq, bool):
            return False
        if seq in rec.applied or (seq <= rec.seq_hi and rec.seq_hi - seq > REORDER_WINDOW):
            return True
        rec.applied.add(seq)
        return False
    def simulate_event(self, node_id: str, ev: dict, t_recv: int, seq: int | None = None):
        if seq is not None:
            ev = {**ev, "seq": seq}     # net.py `_ingest` stamps every applied fact with its seq
        if self._replay(node_id, ev.get("seq")):
            return
        self._heard(node_id, ev.get("seq"))
        for cb in self._cb["event"]: cb(node_id, ev, t_recv)
    def simulate_batch(self, node_id: str, events: list, t_recv: int):
        applied = []
        for ev in events:               # in order: each applied fact raises seq_hi before the next is judged
            if not self._replay(node_id, ev.get("seq")):
                self._heard(node_id, ev.get("seq"))
                applied.append(ev)
        events = applied
        if events:                      # net.py fires on_batch only with applied facts
            for cb in self._cb.get("batch", []): cb(node_id, events, t_recv)
    def simulate_node_message(self, node_id: str, kind: str, body: dict, t_recv: int):
        for cb in self._cb["msg"]: cb(node_id, kind, body, t_recv)
    def simulate_stale(self, node_id: str, age_ms: int):
        if rec := self.nodes.get(node_id):
            rec.fresh = False                   # net.py's sweep: no longer fresh, so a keyless hello may take it (A8)
        for cb in self._cb["stale"]: cb(node_id, age_ms)
    def simulate_return(self, node_id: str):
        self._heard(node_id)
        for cb in self._cb["return"]: cb(node_id)
    def simulate_disconnect(self, node_id: str):
        """A28.3: the socket dropped -- `NetServer._handler`'s finally clause. A FakeNet that cannot do
        this is a FakeNet that hides the path-clearing rule (the F106(b) shape)."""
        self._seen.discard(node_id)             # the socket is gone, so `broadcast` no longer counts it
        if rec := self.nodes.get(node_id):
            rec.ws = None
        for cb in self._cb["gone"]: cb(node_id)

    def evict(self, node_id: str) -> bool:
        """`NetServer.evict`: the socket closes and the record stays (stale, its gun and player forgotten)."""
        rec = self.nodes.get(node_id)
        if rec is None:
            return False
        rec.ws, rec.fresh = None, False         # net.py: `last_seen` is pushed back, so the record is stale at once
        rec.node_key = secrets.token_urlsafe(9)   # ...and its old key reclaims nothing
        rec.displaced_keys.clear()
        rec.player_id = rec.gun_name = rec.gun_tail = None
        self._seen.discard(node_id)
        return True
    def pushes(self, kind: str | None = None, node_id: str | None = None):
        return [p for p in self.pushed if (kind is None or p[1] == kind) and (node_id is None or p[0] in (node_id, None))]


class FakeArmory:
    last_read_ok: bool = True
    corrupt: dict | None = None

    def __init__(self, records: list[ArmoryRecord] | None = None):
        self.records = records or []

    def dismiss_corrupt(self) -> bool:
        """An in-memory armory never has a corrupt inventory to dismiss."""
        return False
    def list(self) -> list[ArmoryRecord]: return list(self.records)
    async def scan(self, duration_s: int = 6) -> list[ScanRow]:
        now = int(time.time() * 1000)
        return [{"tail": r["ble"].get("tail", "0000"), "name": f"{r['sticker']}-{r['ble'].get('tail','0000')}",
                 "basename": r["sticker"], "gun_id": r["gun_id"], "rssi": -60, "identity": "ok", "t": now}
                for r in self.records]
    def bind_player(self, gun_id: str, player_id: str) -> None:
        if gun_id not in {r["gun_id"] for r in self.records}:
            raise KeyError(gun_id)


def demo_armory(n: int = 8) -> list[ArmoryRecord]:
    recs = []
    for i in range(n):
        tail = f"{0x3D4F + i * 0x111:04X}"
        recs.append({"gun_id": f"GUN-{chr(65 + i)}", "sticker": f"GUN-{chr(65 + i)}", "headset_pin": "*****",
                     "ble": {"tail": tail}, "gen": "gen2_3", "fw": "v4.32", "labeled": True})
    return recs


DEMO_NAMES = ["REAPER", "VIPER", "NOMAD", "GHOST", "HAVOC", "SABLE", "ONYX", "DRIFT"]


class DemoDriver:
    """Drives a FakeNet as if N phones were on the LAN: hello/bind, 2 s status, ready-up, acks,
    and — once live — random hits/deaths/respawns so the board moves. Runs as an asyncio task."""

    def __init__(self, session, net: FakeNet, n: int = 8, seed: int = 7, speed: float = 1.0):
        self.s, self.net, self.n, self.rng, self.speed = session, net, n, random.Random(seed), speed
        self.nodes: list[dict] = []
        self.task: asyncio.Task | None = None

    def _now(self) -> int: return self.s.now_ms()

    async def run(self):
        players = list(self.s.players.values())[: self.n]
        guns = {r["gun_id"]: r for r in self.s.armory.list()}
        for i, p in enumerate(players):
            g = guns.get(p.get("gun_id") or "", {"sticker": f"GUN-{i}", "ble": {"tail": "0000"}})
            name = f"{g['sticker']}-{g['ble'].get('tail', '0000')}"
            nid = f"node-{i}"
            self.nodes.append({"node_id": nid, "player_id": p["player_id"], "gun": name, "alive": True,
                               "shots": 0, "dead_until": 0, "seq": 1, "synced": True})
            self.net.simulate_hello(nid, name)
            self.net.simulate_bind(nid, name)
            self.net.simulate_node_message(nid, "ready", {"node_id": nid, "player_id": p["player_id"], "ready": True}, self._now())
        while True:
            await asyncio.sleep(2.0 / self.speed)
            self.tick()

    def _answer_operator(self, now: int, phase: str) -> None:
        """A47: the demo phone answers an operator action with its `operator_result` fact, as
        `engine.js _operator` does: resync/respawn only while LIVE, resync never while down."""
        for (nid, kind, body) in list(self.net.pushed):
            if (nid is None or kind != "control" or body.get("cmd") not in ("resync", "respawn", "relink")
                    or body.get("_answered") or id(body) in self.net.undelivered):
                continue                # a phone with no live socket never received the control (F506)
            body["_answered"] = True
            nd = next((n for n in self.nodes if n["node_id"] == nid and n["player_id"] == body.get("player_id")), None)
            match = self.s.match
            mid = (match.head or {}).get("match_id") if match is not None else None
            if nd is None or not mid or body.get("match_id") != mid:
                continue
            cmd, why = body["cmd"], None
            if cmd != "relink" and phase != "live":
                why = "not live"
            elif cmd == "resync" and not nd["alive"]:
                why = "down"
            elif cmd == "respawn":
                nd["alive"] = True
                nd["dead_until"] = 0
                self.net.simulate_event(nid, {"type": "respawn", "t": now, "match_id": mid, "node_id": nid,
                                              "player_id": nd["player_id"], "operator": True}, now, seq=nd["seq"])
                nd["seq"] += 1
            self.net.simulate_event(nid, {"type": "operator_result", "t": now, "match_id": mid, "node_id": nid,
                                          "player_id": nd["player_id"], "cmd": cmd, "ok": why is None,
                                          **({"why": why} if why else {})}, now, seq=nd["seq"])
            nd["seq"] += 1

    def tick(self):
        now = self._now()
        phase = self.s.phase
        for nd in self.nodes:
            match = self.s.match
            scorer = match.scorer if match is not None else None
            st = scorer.stats.get(nd["player_id"]) if scorer else None
            arm = {"muster": "kitted", "build": "kitted", "kit": "kitted", "lobby": "lobby" if self.s.lobby_pushed else "kitted",
                   "armed": "armed", "live": "live", "recap": "kitted"}[phase]
            pool = nd.get("pool") or (45, 70)
            match = self.s.match
            head = match.head if match is not None else None
            body = {"node_id": nd["node_id"], "player_id": nd["player_id"], "hp": pool[0] if nd["alive"] else 0, "armor": pool[1] if nd["alive"] else 0,
                    # A37/R2-3: this fake stands in for a gun that HAS answered -- `nd["pool"]` is the
                    # pool the demo wants MC to see, not a phone-side model of it. An omitted
                    # `pool_src` would make `_check_pool` silent and the demo's stale-pool node moot.
                    "pool_src": "gun",
                    **({"config_id": nd["config_id"]} if nd.get("config_id") else {}),
                    "ammo": 36, "alive": nd["alive"], "shots": nd["shots"], "battery": 60 + (hash(nd["node_id"]) % 40),
                    "fw": "v4.32", "arm_state": arm, "synced": True, "match_id": head["match_id"] if head else None,
                    "preflight": {"ssid_ok": True, "mc_reachable": True, "auto_join_ok": True, "cellular_off": True, "dnd_on": True,
                                  "phone_batt": 80, "screen_on": True, "foreground": True, "gun_linked": True, "headset_ok": True}}
            if arm == "armed" and head:
                body["t_minus_ms"] = max(0, head["go_live_t"] - now)
            if not nd["alive"]:
                body["deadline_s"] = max(0, (nd["dead_until"] - now) // 1000)
            self.net.simulate_status(nd["node_id"], body, now)
        # answer config pushes with acks
        for (nid, kind, body) in list(self.net.pushed):
            if kind == "config" and not body.get("_acked"):
                body["_acked"] = True
                target = [n for n in self.nodes if n["player_id"] == body["frames"]["player_id"]]
                for n in target:
                    # A36: answer from the HEAD THIS NODE WAS SENT, the way a tagger does -- the $ALCD
                    # echo carries the magazine the `$WEAP,0` frame just wrote, and the node then
                    # reports that head's `$PSET` pool on every heartbeat. Without this the demo acked
                    # with a frame that says nothing, so both A36 checks were unreachable in `--demo`
                    # and could have shipped reading nothing but their own defaults.
                    head = (body.get("frames") or {}).get("head")
                    n["config_id"] = body["config"]["config_id"]
                    n["pool"] = _frames.head_pool(head)
                    ammo = _frames.head_spawn_ammo(head)
                    echo = f"$ALCD,{ammo[0]},100,0,{ammo[1]},0,*" if ammo else "$LCD,0,0,0,0,0,0,*"
                    self.net.simulate_node_message(n["node_id"], "ack_config",
                        {"config_id": body["config"]["config_id"], "ok": True, "gun_echo": echo}, now)
        self._answer_operator(now, phase)
        match = self.s.match
        head = match.head if match is not None else None
        if phase != "live" or not head:
            return
        mid = head["match_id"]
        alive = [n for n in self.nodes if n["alive"]]
        for nd in self.nodes:
            if not nd["alive"] and now >= nd["dead_until"]:
                nd["alive"] = True
                self.net.simulate_event(nd["node_id"], {"type": "respawn", "t": now, "match_id": mid, "node_id": nd["node_id"], "player_id": nd["player_id"]}, now, seq=nd["seq"]); nd["seq"] += 1
        if len(alive) >= 2 and self.rng.random() < 0.6:
            shooter, victim = self.rng.sample(alive, 2)
            sp = self.s.players[shooter["player_id"]]
            shooter["shots"] += self.rng.randint(3, 9)
            for k in range(self.rng.randint(1, 3)):
                self.net.simulate_event(victim["node_id"], {"type": "hit_taken", "t": now - 300 + k * 50, "match_id": mid, "node_id": victim["node_id"],
                    "player_id": victim["player_id"], "shooter_num": sp["player_num"], "shooter_team": 1, "dmg": 9}, now, seq=victim["seq"]); victim["seq"] += 1
            if self.rng.random() < 0.35:
                victim["alive"] = False
                victim["dead_until"] = now + 1000 * self.s.config["respawn"]["delay_s"]
                self.net.simulate_event(victim["node_id"], {"type": "death", "t": now, "match_id": mid, "node_id": victim["node_id"],
                    "player_id": victim["player_id"], "shooter_num": sp["player_num"], "shooter_team": 1}, now, seq=victim["seq"]); victim["seq"] += 1
