"""Kit-true combat for the chaos field (brx-chaos-10p, 2026-12-08).

The plain chaos actions (`hit`, `kill`) send a damage number the harness picks. That proves MC's scoring, but a
match where every player carries a different kit never happens on the wire. This module gives each ChaosNode a
GUN: a `fake.FakeTagger` armed with the frames MC actually pushed to that node (the head, the spawn burst, the life's
`$SIR` table), and lets the field fire each player's real compiled words at each other.

What a kit shot does, mirroring `app/src/engine.js` (`_hpHitTaken`, `_poisonHit`, `_selfHitHp`, `_stun`):

* the shooter's gun fires its ACTIVE slot (`$WEAP` t3 protocol, t4 subtype, t5 magnitude) and spends a round
  (melee spends none). A two-word weapon (t12 headset magnitude) sends its second word in the same shot group;
* the victim's gun looks the word up in the `$SIR` table it HOLDS and applies the row's function (the FakeTagger's
  bench-measured classes: plain damage drains shield, armour, health; fn 2/6 armour piercing takes health only;
  36/37 multiply; a status row moves no pool);
* the victim's phone emits `hit_taken` with `dmg` = the pool drop (engine: dmg is the pool delta, never the wire
  magnitude), `ir_proto`, `ir_subtype`, `shot_group` and `weapon_id`, and a `death` when the pool reaches 0
  (`melee: true` for protocol 13);
* a word on a protocol in the bundle's `dot` table poisons (S16): `kit_poison_tick` drains the outermost pool with a
  negative `$LIFE` and books no `hit_taken`; a lethal tick credits the last applier (`dot: true`);
* with `config.stun`, a protocol-8 word (the charge rifle's, fn 23) stuns: the gun cannot fire for a few steps, and
  melee still lands (Tony 2026-10-16);
* the shooter's own word on its own gun (an indoor bounce, F438) is given back with no fact at all.

What this does NOT model, said plainly: weapon heat (the energy rifle's 99 lock) and the charge rifle's charge lock
(both are the phone's ammo accounting, invisible to MC), crit words (`$WEAP` t6), the recoil/accuracy writes, the
1000 ms pairing gate (every word here lands with its `$HP` at once), and real time: a stun, a poison and a respawn
last a number of STEPS, not seconds. The FakeTagger's own documented gaps apply too: armour overflow to shield, and the
measured enemy-side armour strip of fn 20 and 22 (the Breacher): the fake and the oracle give 0 there (F701). A stun
is the phone's rule and MC never sees it, so the model ENFORCES it (`KitGun.can_fire`) rather than checks it:
`test_chaos_stage.py` checks the engine mirror.
"""
from __future__ import annotations

import random
import time
from typing import Any

from ..fake import FakeTagger
from .invariants import taken_facts
from .match_access import match_scorer
from .registry import InvariantError, action, invariant
from .world import World

MELEE_PROTO = 13
EMP_PROTO = 8
MELEE_SLOT = 4
STUN_STEPS = 3
# `$WEAP` token N is split index N + 1 (index 1 is the slot), `frames.py` / `compile.WeaponCatalog._T`.
_I_PROTO, _I_SUB, _I_DMG, _I_HEADSET, _I_MAG, _I_RESERVE = 4, 5, 6, 13, 17, 18


def _toks(frame: str) -> list[str]:
    return frame.strip().rstrip("*").rstrip(",").split(",")


def _int(parts: list[str], i: int, default: int = 0) -> int:
    try:
        return int(parts[i]) if i < len(parts) and parts[i].strip() else default
    except ValueError:
        return default


def weapon_words(head: list[str]) -> dict[int, dict[str, int]]:
    """Per `$WEAP` slot in a head: the word it fires and its magazine (the damage-relevant tokens only)."""
    out: dict[int, dict[str, int]] = {}
    for f in head:
        if not f.startswith("$WEAP,"):
            continue
        p = _toks(f)
        out[_int(p, 1)] = {"proto": _int(p, _I_PROTO), "sub": _int(p, _I_SUB), "dmg": _int(p, _I_DMG),
                           "headset": _int(p, _I_HEADSET), "mag": _int(p, _I_MAG), "reserve": _int(p, _I_RESERVE)}
    return out


def pset_pool(head: list[str]) -> tuple[int, int, int] | None:
    for f in head:
        if f.startswith("$PSET,"):
            p = _toks(f)
            return _int(p, 3), _int(p, 4), _int(p, 5)
    return None


def sir_table(rows: list[str]) -> dict[tuple[int, int], int]:
    """`$SIR,<proto>,<sub>,<snd>,<fn>,...` rows -> {(proto, sub): fn}, as the gun keys them."""
    out: dict[tuple[int, int], int] = {}
    for f in rows:
        p = _toks(f)
        if len(p) >= 5:
            out[(_int(p, 1), _int(p, 2))] = _int(p, 4)
    return out


class KitGun:
    """One player's gun, armed from the bundle MC pushed to that player's node."""

    def __init__(self, bundle: dict, config: dict | None):
        self.bundle = bundle
        self.config_id = bundle.get("config_id")
        self.stun_on = isinstance((config or {}).get("stun"), dict)
        self.dot = {int(k): v for k, v in (bundle.get("dot") or {}).items()}
        self.slots = weapon_words(bundle.get("head") or [])
        self.t = FakeTagger("chaos-kit", clock=time.monotonic)
        for f in bundle.get("head") or []:
            self.t.write(f)
        self.active = 0
        self.stunned_until = -1          # a world step; the gun cannot fire a non-melee slot before it
        self.poison: dict[str, Any] | None = None
        self._life(bundle.get("spawn") or [])

    def _life(self, frames: list[str]) -> None:
        """A spawn or a revive burst, then the life's real `$SIR` table (the head's rows are fn 28 until the arm,
        engine.js `_writeHead`), then spawn protection off (the chaos field plays with `protect_ms` 0)."""
        for f in frames:
            self.t.write(f)
        pool = self.bundle.get("sir_pool") or []
        for f in (pool[0] if pool else []):
            self.t.write(f)
        if self.bundle.get("spawn_protect_off"):
            self.t.write(self.bundle["spawn_protect_off"])
        self.active, self.poison, self.stunned_until = 0, None, -1    # engine.js `_death`: `_stunRestore('died')`
        self.t.drain()

    def revive(self) -> None:
        rp = self.bundle.get("respawn_profile") or {}
        # a timed respawn plays the profile's `revive` (engine.js); `spawn` is the go-live write with the `$PLAYX` lead
        self._life(rp.get("revive") or self.bundle.get("revive") or self.bundle.get("spawn") or [])

    def pools(self) -> tuple[int, int, int]:
        return self.t.hp, self.t.armor, self.t.shield

    @property
    def alive(self) -> bool:
        return bool(self.t.alive)

    def can_fire(self, slot: int, step: int) -> bool:
        if slot not in self.slots:
            return False
        if slot != MELEE_SLOT and step < self.stunned_until:
            return False                       # stun blocks fire, never melee
        return slot == MELEE_SLOT or self.t.mag.get(slot, 0) > 0

    def fire(self, slot: int) -> list[tuple[int, int, int]]:
        """Spend a round from `slot`; the words it sends as (proto, sub, magnitude)."""
        w = self.slots[slot]
        if slot != MELEE_SLOT:
            self.t.fire(slot)
            self.t.drain()
        words = [(w["proto"], w["sub"], w["dmg"])]
        if w["headset"] > 0:
            words.append((w["proto"], w["sub"], w["headset"]))
        return words

    def take(self, team: int, num: int, word: tuple[int, int, int]) -> tuple[bool, int]:
        """Apply one IR word. (landed: the gun registered it with a `$HIR`, damage: the pool drop)."""
        before = sum(self.pools())
        self.t.receive_ir(team, num, proto=word[0], mag=word[2], sub=word[1])
        out = self.t.drain()
        return any(f.startswith("$HIR") for f in out), before - sum(self.pools())

    def reload(self) -> None:
        """The reload lever (gun-native): the active slot's magazine fills from its reserve."""
        s = self.active
        if s == MELEE_SLOT or s not in self.slots:
            return
        need = max(0, self.slots[s]["mag"] - self.t.mag.get(s, 0))
        move = min(need, self.t.reserve.get(s, 0))
        self.t.mag[s] = self.t.mag.get(s, 0) + move
        self.t.reserve[s] = self.t.reserve.get(s, 0) - move


# The first players carry these, so every kit run mixes the guns the brief names (Energy Rifle heat, Charge Rifle
# locks, poison, AP, Easy Reload); the rest draw at random from the ruleset's own pools.
FEATURED: tuple[dict, ...] = (
    {"weapons": ["energy_rifle", "usp"], "perk": "armor_piercing"},
    {"weapons": ["charge_rifle", "deagle"]},
    {"weapons": ["toxin_rifle", "shotgun"], "perk": "fast_hands"},
    {"weapons": ["sniper_rifle"], "perk": "body_armor"},
    {"weapons": ["assault_rifle"], "easy_reload": True},
    {"weapons": ["shotgun", "stripper"], "perk": "extended_mags"},
)


def draw_kit(session, i: int, rng: random.Random) -> dict:
    """Player `i`'s loadout request: a featured kit for the first few, else a seeded draw from the ruleset's pools.
    MC's own policy then fixes what the ruleset forbids (Easy Reload drops a secondary), as it does for a phone."""
    if i < len(FEATURED):
        k = FEATURED[i]
    else:
        pool = session.loadout_pool()
        first = rng.choice(pool["primary"])
        k = {"weapons": [first]}
        if rng.random() < 0.6:
            k["weapons"].append(rng.choice([w for w in pool["secondary_weapons"] if w != first]))
        if rng.random() < 0.7 and pool.get("perks"):
            k["perk"] = rng.choice(pool["perks"])
        if rng.random() < 0.1:
            k = {"weapons": [first], "easy_reload": True}
    lo: dict = {"weapons": [{"weapon_id": w} for w in k["weapons"]]}
    if k.get("perk"):
        lo["perk"] = k["perk"]
    if k.get("easy_reload"):
        lo["overrides"] = {"easy_reload": True}
    return lo


# ------------------------------------------------------------------------------------ the world side
def kit_of(world: World, i: int) -> KitGun | None:
    """Node `i`'s gun, armed (or re-armed after a new config) from the frames the node holds now."""
    n = world.nodes[i]
    frames = n.context.get("frames") if isinstance(n.context.get("frames"), dict) else None
    if not frames or not frames.get("head"):
        return None
    gun: KitGun | None = n.kit
    # Re-arm only when the phone would write a new head (a new config, or new frames): a welcome after a reconnect
    # decodes the same bundle again, and the gun keeps its ammo, pools and poison through that.
    if gun is None or gun.config_id != frames.get("config_id") or gun.bundle.get("head") != frames.get("head"):
        gun = KitGun(frames, n.context.get("config") if isinstance(n.context.get("config"), dict) else None)
        n.kit = gun
    return gun


def _log(world: World) -> list[dict]:
    if world.kit_shots is None:
        world.kit_shots = []
    return world.kit_shots


def _armed(world: World) -> list[int]:
    return [n.index for n in world.alive_nodes() if kit_of(world, n.index) is not None]


def _sync(world: World, i: int) -> None:
    n, gun = world.nodes[i], kit_of(world, i)
    if gun is not None:
        n.hp, n.armor = gun.t.hp, gun.t.armor


def _weapon_id(world: World, i: int, slot: int) -> str | None:
    if slot == MELEE_SLOT:
        return "melee"
    pid = world.players[i]["player_id"]
    p = world.session.players.get(pid) or {}
    ws = (p.get("loadout") or {}).get("weapons") or []
    if slot < len(ws):
        return ws[slot].get("weapon_id")
    for row in world.session.station_registry.powerup_slots():
        if row["slot"] == slot:
            return row["weapon_id"]
    return None


def _pick_kit_shot(world: World, rng: random.Random):
    armed = _armed(world)
    if len(armed) < 2:
        return None
    shooter = rng.choice(armed)
    gun = kit_of(world, shooter)
    assert gun is not None
    st = world.players[shooter]["team_id"]
    ffa = world.scenario.mode == "ffa"
    enemies = [i for i in armed if i != shooter and (ffa or world.players[i]["team_id"] != st)]
    friends = [i for i in armed if i != shooter and not ffa and world.players[i]["team_id"] == st]
    pool = friends if friends and rng.random() < 0.05 else enemies   # a friendly word now and then: FF off, nothing lands
    if not pool:
        return None
    slot = gun.active if gun.can_fire(gun.active, world.step) else MELEE_SLOT
    return {"shooter": shooter, "victim": rng.choice(pool), "slot": slot, "rounds": rng.choice((1, 2, 3, 6))}


@action("kit_shot", pick=_pick_kit_shot)
async def kit_shot(world: World, shooter: int, victim: int, slot: int, rounds: int) -> None:
    """The shooter fires `rounds` pulls of a slot of their COMPILED kit at the victim (see the module doc)."""
    sg, vg = kit_of(world, shooter), kit_of(world, victim)
    sn, vn = world.nodes[shooter], world.nodes[victim]
    if sg is None or vg is None or sn.gun_locked or vn.gun_locked:
        return      # a locked gun neither fires nor registers a hit (F694); a script may still name it
    sp = world.players[shooter]
    num, tid = sp["player_num"], world.tid(sp["team_id"])
    for _ in range(rounds):
        if not (sn.alive and vn.alive and vg.alive and sn.arm_state == "live" and vn.arm_state == "live"):
            return
        if not sg.can_fire(slot, world.step):
            _log(world).append({"step": world.step, "refused": True, "shooter": shooter, "slot": slot,
                                "stunned": world.step < sg.stunned_until})
            return
        world.shot_group += 1
        words = sg.fire(slot)
        for word in words:
            if not vg.alive:
                break
            before = vg.pools()
            landed, dmg = vg.take(tid, num, word)
            _sync(world, victim)
            rec = {"step": world.step, "shooter": shooter, "victim": victim, "slot": slot, "word": list(word),
                   "before": list(before), "dmg": dmg, "config_id": vg.config_id, "shooter_cfg": sg.config_id,
                   "seq": None, "death_seq": None}
            if landed and word[0] in vg.dot and vg.alive:
                spec = vg.dot[word[0]]
                vg.poison = {"num": num, "team": tid, "per": int(spec["per_tick"]),
                             "ticks": max(1, int(spec["duration_ms"]) // max(1, int(spec["tick_ms"])))}
            if landed and word[0] == EMP_PROTO and vg.stun_on and vg.alive:     # engine.js `_stun` refuses a dead player
                vg.stunned_until = world.step + STUN_STEPS
            if dmg > 0:
                rec["seq"] = vn.emit({"type": "hit_taken", "shooter_num": num, "shooter_team": tid, "dmg": dmg,
                                      "ir_proto": word[0], "ir_subtype": word[1], "sensor": 0,
                                      "shot_group": world.shot_group, **_wid(world, shooter, slot)})
            if not vg.alive:
                vn.alive = False
                vn.hp = 0
                death = {"type": "death", "shooter_num": num, "shooter_team": tid}
                if word[0] == MELEE_PROTO:
                    death["melee"] = True
                rec["death_seq"] = vn.emit(death)
            _log(world).append(rec)


def _wid(world: World, i: int, slot: int) -> dict:
    wid = _weapon_id(world, i, slot)
    return {"weapon_id": wid} if wid else {}


def _pick_swap(world: World, rng: random.Random):
    armed = _armed(world)
    if not armed:
        return None
    i = rng.choice(armed)
    gun = kit_of(world, i)
    assert gun is not None
    slots = sorted(s for s in gun.slots if s != gun.active)
    return {"node": i, "slot": rng.choice(slots)} if slots else None


@action("kit_swap", pick=_pick_swap)
async def kit_swap(world: World, node: int, slot: int) -> None:
    """The player swaps weapon (the ALT button, or the melee button): the next pulls fire that slot's word."""
    gun = kit_of(world, node)
    if gun is not None and slot in gun.slots:
        gun.active = slot


def _pick_reload(world: World, rng: random.Random):
    armed = _armed(world)
    return {"node": rng.choice(armed)} if armed else None


@action("kit_reload", pick=_pick_reload)
async def kit_reload(world: World, node: int) -> None:
    """The reload lever (Easy Reload's ALT remap is the same refill): the active magazine fills from the reserve."""
    gun = kit_of(world, node)
    if gun is not None:
        gun.reload()


def _pick_poison_tick(world: World, rng: random.Random):
    poisoned = [i for i in _armed(world) if getattr(kit_of(world, i), "poison", None)]
    return {"node": rng.choice(poisoned)} if poisoned else None


@action("kit_poison_tick", pick=_pick_poison_tick)
async def kit_poison_tick(world: World, node: int) -> None:
    """One S16 poison tick: a negative `$LIFE` on the outermost non-empty pool (no spill), no `hit_taken`. A lethal
    tick is a death credited to the last applier, with `dot: true` (engine.js `_poisonStrike`, `_death`)."""
    gun, n = kit_of(world, node), world.nodes[node]
    if gun is None or not gun.poison or not n.alive or not gun.alive:
        return
    p = gun.poison
    hp, armor, shield = gun.pools()
    k = p["per"]
    gun.t.write(f"$LIFE,0,0,-{k},*" if shield > 0 else f"$LIFE,0,-{k},0,*" if armor > 0 else f"$LIFE,-{k},0,0,*")
    gun.t.drain()
    _sync(world, node)
    p["ticks"] -= 1
    if p["ticks"] <= 0:
        gun.poison = None
    if not gun.alive:
        n.alive = False
        n.hp = 0
        seq = n.emit({"type": "death", "shooter_num": p["num"], "shooter_team": p["team"], "dot": True})
        _log(world).append({"step": world.step, "dot_death": True, "victim": node, "num": p["num"], "death_seq": seq})


def _pick_self_bounce(world: World, rng: random.Random):
    armed = _armed(world)
    if not armed:
        return None
    i = rng.choice(armed)
    gun = kit_of(world, i)
    assert gun is not None
    return {"node": i, "slot": gun.active} if gun.active in gun.slots else None


@action("kit_self_bounce", pick=_pick_self_bounce)
async def kit_self_bounce(world: World, node: int, slot: int) -> None:
    """F438: the player's own round bounces into their own headset. With friendly fire off the gun refuses it; with
    it on (FFA plays on one $TID) the pools drop and the phone gives them back at once (`_selfHitHp`): a `$LIFE` set
    back to the pre-hit pools, which also revives a lethal one. No fact reaches MC: no hit, no death, no poison."""
    gun, n = kit_of(world, node), world.nodes[node]
    if gun is None or not n.alive or slot not in gun.slots:
        return
    p = world.players[node]
    before = gun.pools()
    w = gun.slots[slot]
    gun.take(world.tid(p["team_id"]), p["player_num"], (w["proto"], w["sub"], w["dmg"]))
    if gun.pools() != before or not gun.alive:
        gun.t.write(f"$LIFE,{before[0]},{before[1]},{before[2]},1,*")
        gun.t.drain()
    _log(world).append({"step": world.step, "self": True, "node": node, "before": list(before),
                        "after": list(gun.pools())})


def _pick_stun(world: World, rng: random.Random):
    return None    # script-only: a random mix stuns through the charge rifle's protocol-8 word


@action("kit_stun", pick=_pick_stun)
async def kit_stun(world: World, node: int, steps: int) -> None:
    """Script-only: the node's gun is stunned (an EMP) for `steps` steps."""
    gun = kit_of(world, node)
    if gun is not None:
        gun.stunned_until = world.step + steps


def _pick_kit_pickup(world: World, rng: random.Random):
    from .station_actions import _pick_powerup_claim
    p = _pick_powerup_claim(world, rng)
    if p is None or kit_of(world, p["node"]) is None:
        return None
    return p


@action("kit_pickup", pick=_pick_kit_pickup)
async def kit_pickup(world: World, node: int, nid: str) -> None:
    """A player takes an item from a powerup station (the real `pickup` fact). A weapon item (rockets, the rail gun:
    the heavies are pickup-only) loads its charges into the spare slot MC armed for it and the player swaps to it."""
    from .station_actions import powerup_claim
    item = ((world.session.station_registry.assignment(nid) or {}).get("item") or {})
    await powerup_claim(world, node, nid)
    gun = kit_of(world, node)
    if gun is None or item.get("kind") != "weapon":
        return
    for row in world.session.station_registry.powerup_slots():
        if row["weapon_id"] == item.get("weapon_id") and row["slot"] in gun.slots:
            gun.t.write(f"$AMMO,{row['slot']},{int(item.get('charges') or 1)},0,1,*")
            gun.t.drain()
            gun.active = row["slot"]


# ------------------------------------------------------------------------------------ the oracle
def _oracle(world: World, pid: str) -> dict | None:
    """A FRESH compile of the rostered player with the running match's config: what the node should hold. Cached
    per (config_id, player), so a 20-node run compiles each kit once."""
    cache = world.kit_oracle
    s = world.session
    cfg_id = s.config.get("config_id")
    key = (cfg_id, pid, len(s.players))
    if key not in cache:
        p = s.players.get(pid)
        if p is None:
            return None
        from ..mc.compile import Compiler
        # The hit plan from the roster as it stands (and the pickup carrier), built here, not MC's pinned one: every
        # gun's `$SIR` table must cover every weapon on the field (A17), so a plan MC pinned too early shows up.
        carrier = Compiler._pickup_carrier(s.station_registry.powerup_slots())
        plan = s.compiler.hit_plan(list(s.players.values()) + carrier, rekey=bool(s.config.get("hit_audio_rekey", False)))
        b = s.compiler.compile(s._compile_config(), p, s.teams, plan=plan)
        cache[key] = {"slots": weapon_words(b["head"]), "pool": pset_pool(b["head"]),
                      "sir": sir_table((b.get("sir_pool") or [[]])[0]), "config_id": b.get("config_id")}
    return cache[key]


def _expected_drop(fn: int | None, mag: int, before: list[int], cap: list[int], same_team: bool, ff: bool) -> int:
    """The pool drop the bench-measured `$SIR` function classes give (fake.py `_SIR_FN_*`), from the pre-hit pools.
    Polarity as the gun applies it: with friendly fire off, damage lands only from the other team and support (heal,
    armour, shield) only from the own team; with it on (`team_damage_on`, a one-team FFA) both land from anyone. A
    support row gives a NEGATIVE drop, up to the victim's compiled `$PSET` cap. The gap the fake leaves: fn 20 and 22
    from an ENEMY strip armour on a real gun (bench 2026-09-18); the fake and this oracle give 0."""
    from ..fake import _SIR_FN_AP, _SIR_FN_ALLY, _SIR_FN_ARMOR, _SIR_FN_DAMAGE, _SIR_FN_HEAL, _SIR_FN_SHIELD, _SIR_FN_X125, _SIR_FN_X2
    hp, armor, shield = before
    if fn is None or mag == 0 or (not ff and (fn in _SIR_FN_ALLY) != same_team):
        return 0
    if fn in _SIR_FN_AP:
        return min(hp, mag)
    if fn in _SIR_FN_DAMAGE or fn in _SIR_FN_X125 or fn in _SIR_FN_X2:
        d = mag if fn in _SIR_FN_DAMAGE else (mag * 5 // 4 if fn in _SIR_FN_X125 else mag * 2)
        return min(hp + armor + shield, d)
    for fns, i in ((_SIR_FN_HEAL, 0), (_SIR_FN_ARMOR, 1), (_SIR_FN_SHIELD, 2)):
        if fn in fns:
            return -max(0, min(cap[i], before[i] + mag) - before[i])
    return 0


@invariant("kit_damage_matches_compile")
def kit_damage_matches_compile(world: World) -> None:
    """Kit runs only. (1) Every live node holds the kit a fresh compile of its rostered player gives: the same word,
    magazine and reserve per `$WEAP` slot and the same `$PSET` pool (a push routed to the wrong node, or a stale head
    after a restart, breaks it). (2) Every kit hit's `dmg` is the drop that the shooter's COMPILED word and the
    victim's COMPILED `$SIR` row give from the victim's pre-hit pools; a hit nobody's kit can deal breaks it.
    (3) MC scored each delivered kit hit with that `dmg`, that shooter and that victim. (4) No hit or kill on MC's
    board names its own victim as the shooter (F438)."""
    if not world.scenario.kits or world.session.match is None:
        return
    shots = world.kit_shots or []
    s = world.session
    for n in world.nodes:
        if n.arm_state != "live" or n.index >= len(world.players) or n.index in world.benched:
            continue
        frames = n.context.get("frames") if isinstance(n.context.get("frames"), dict) else None
        if not frames or frames.get("config_id") != s.config.get("config_id"):
            raise InvariantError("kit_damage_matches_compile", f"node {n.index} is LIVE with "
                                 f"{'no frames' if not frames else 'the frames of config ' + str(frames.get('config_id'))}"
                                 f" (the match runs config {s.config.get('config_id')})")
        want = _oracle(world, world.players[n.index]["player_id"])
        if want is None:
            continue
        held = weapon_words(frames.get("head") or [])
        if held != want["slots"]:
            raise InvariantError("kit_damage_matches_compile",
                                 f"node {n.index} holds $WEAP {held}, its rostered kit compiles to {want['slots']}")
        if pset_pool(frames.get("head") or []) != want["pool"]:
            raise InvariantError("kit_damage_matches_compile",
                                 f"node {n.index} holds pool {pset_pool(frames['head'])}, the kit compiles to {want['pool']}")
    delivered = {(nid, seq) for nid, seq, _ in world.ledger.delivered(world.nodes)}
    from ..mc.compile import team_damage_on
    sc = match_scorer(s)
    mc_hits: dict = {}
    taken: set = set()
    if sc is not None:
        for (t, shooter, victim, dmg), src in zip(sc.hits_log, sc._hit_src):
            mc_hits.setdefault(src, []).append((shooter, victim, dmg))
        taken = {f["key"] for f in taken_facts(world, sc) if f["kind"] == "hit_taken" and f["status"] == "scored"}
    for r in shots:
        if r.get("refused") or r.get("self") or r.get("dot_death"):
            continue
        shooter_pid = world.players[r["shooter"]]["player_id"]
        victim_pid = world.players[r["victim"]]["player_id"]
        if r["config_id"] != s.config.get("config_id"):
            continue
        sw = (_oracle(world, shooter_pid) or {}).get("slots", {}).get(r["slot"])
        vt = (_oracle(world, victim_pid) or {}).get("sir", {})
        if sw is None:
            raise InvariantError("kit_damage_matches_compile", f"step {r['step']}: node {r['shooter']} fired slot "
                                                               f"{r['slot']}, which its compiled kit does not have")
        words = [[sw["proto"], sw["sub"], sw["dmg"]]] + ([[sw["proto"], sw["sub"], sw["headset"]]] if sw["headset"] > 0 else [])
        if r["word"] not in words:
            raise InvariantError("kit_damage_matches_compile",
                                 f"step {r['step']}: node {r['shooter']} sent {r['word']}, its kit compiles to {words}")
        same = world.players[r["shooter"]]["team_id"] == world.players[r["victim"]]["team_id"]
        fn = vt.get((r["word"][0], r["word"][1]))
        cap = (_oracle(world, victim_pid) or {}).get("pool") or [0, 0, 0]
        want = _expected_drop(fn, r["word"][2], r["before"], list(cap), same, team_damage_on(s._compile_config()))
        if r["dmg"] != want:
            raise InvariantError("kit_damage_matches_compile",
                                 f"step {r['step']}: word {r['word']} (fn {fn}) on pools {r['before']} took {r['dmg']}, "
                                 f"the compiled kits say {want}")
        key = (world.nodes[r["victim"]].node_id, r["seq"])
        if r["seq"] is not None and key in delivered and key in taken:      # MC took it: one hit, as sent
            if mc_hits.get(key) != [(shooter_pid, victim_pid, r["dmg"])]:
                raise InvariantError("kit_damage_matches_compile",
                                     f"step {r['step']}: MC logged hit {key} as {mc_hits.get(key)}, the field sent "
                                     f"{(shooter_pid, victim_pid, r['dmg'])} once")
    if sc is not None:
        for (_t, shooter, victim, _dmg) in sc.hits_log:
            if shooter == victim:
                raise InvariantError("kit_damage_matches_compile", f"MC booked a hit by {shooter} on themselves")
