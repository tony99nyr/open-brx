"""Ten to twenty players, real kits, and the 2026-12-06 field faults (brx-chaos-10p, Tony 2026-12-08: "vet games
with 10 players too as a hardening pass ... invent some more scenarios with more players and game types and gun
combinations").

Every scenario here has at least ten player nodes. Each player carries a kit from the real catalogue (`kit.py`
`draw_kit`: the first six are the featured kits, Energy Rifle + AP, Charge Rifle, Toxin Rifle, Sniper + Body Armour,
Easy Reload, Shotgun + Extended Mags; the rest draw from the ruleset's pools), and combat fires each player's COMPILED
words (`kit_shot`). `kit_damage_matches_compile` holds every hit to the compiled kits.

CI runs one seed of each of the first scenarios; the 20-node ones are explore-only (and the soak's job).
"""
from __future__ import annotations

from ..registry import Scenario, scenario
from ._koth_shared import koth_winner_check
from .domination_hills import HILL_MIX, SETUP as HILL_SETUP, domination_hills_check
from .mixed import FFA_TEAMS, kills_winner_check
from .targeted import _mc_kept_up

# Kit combat in place of the harness-damage `hit`/`kill`. The wire, clock and MC faults of `mixed.MIX` stay.
KIT_MIX = {
    "kit_shot": 12, "kit_swap": 2, "kit_reload": 2.5, "kit_poison_tick": 3, "kit_self_bounce": 0.8,
    "respawn": 6, "trade": 1, "team_credit_kill": 0.4,
    "drop": 1.5, "reconnect": 2, "duplicate": 1.5, "clock_jump": 1, "late_join": 0.5,
    "stale_match_fact": 0.4, "stale_head": 0.4, "garbage": 0.4, "mc_restart": 0.5,
}
# The field of 2026-12-06 on top.
FIELD_MIX = {**KIT_MIX, "wifi_exodus": 1.2, "reconnect": 1.5, "gun_lock": 0.6, "gun_recover": 1.0, "lan_move": 0.3}
STUN = {"stun": {"duration_s": 5}}

scenario(Scenario(
    name="tdm-12p-kits", mode="tdm", nodes=12, steps=50, finish="end", kits=True,
    doc="Six v six TDM, every player on a different real kit, with the wire and MC faults: each hit is the compiled "
        "kits' damage, and kills, poison and Easy Reload all score.",
    weights=KIT_MIX, config={**STUN, "scoring": {"frag_limit": 25, "win_by": "kills"}},
    checks=(kills_winner_check,), ci_seeds=(1,),
))

scenario(Scenario(
    name="tdm-10v6-kits", mode="tdm", nodes=16, steps=50, finish="end", kits=True, team_split=(10, 6),
    doc="Uneven teams, ten against six, on real kits. The big team's kills and the small team's do not mix up.",
    weights=KIT_MIX, config={"scoring": {"frag_limit": 30, "win_by": "kills"}},
    checks=(kills_winner_check,), ci_seeds=(1,),
))

scenario(Scenario(
    name="ffa-14p-kits", mode="ffa", nodes=14, steps=50, finish="time", kits=True,
    doc="Free for all at fourteen, on one $TID with friendly fire on: every word lands on anyone but its own gun, "
        "whose bounce the phone gives back (F438).",
    weights={**KIT_MIX, "kit_self_bounce": 2},
    config={**STUN, "teams": FFA_TEAMS, "scoring": {"frag_limit": 10, "win_by": "kills"}},
    checks=(kills_winner_check,), ci_seeds=(1,),
))

_KOTH_SETUP = [
    {"name": "station_assign_control", "params": {"nid": "utility-hill"}},
    {"name": "station_assign_powerup", "params": {"nid": "utility-rockets", "preset": "rockets"}},
    {"name": "station_assign_powerup", "params": {"nid": "utility-rail", "preset": "rail_gun"}},
    {"name": "field_join", "params": {}},
    {"name": "lobby_push", "params": {}},
    {"name": "bench_player", "params": {"node": 5}},
]

scenario(Scenario(
    name="koth-12p-stations", mode="koth", nodes=12, steps=50, finish="end", kits=True, real_stations=True,
    doc="KOTH with a real Stick hill AND phone hill reports together, the heavies as pickups (rockets, rail gun), a "
        "player stood down in the middle of LOBBY and a late joiner: the hill still decides it.",
    setup_script=_KOTH_SETUP,
    weights={**KIT_MIX, "possession": 3, "possession_station": 3, "kit_pickup": 1.5, "powerup_reset": 0.8,
             "late_join": 1.0},
    checks=(koth_winner_check,), ci_seeds=(1,),
))

scenario(Scenario(
    name="domination-16p-hills", mode="domination", nodes=16, steps=50, finish="hill_end", kits=True,
    real_stations=True,
    doc="Phone-scored Domination on three real hills with sixteen players on real kits: the recap's points are the "
        "hills' owner timelines through kit combat, drops and Stick drops.",
    setup_script=HILL_SETUP,
    weights={**{k: v for k, v in HILL_MIX.items() if k not in ("hit", "kill", "reorder")},
             "kit_shot": 6, "kit_reload": 1, "kit_swap": 1, "kit_poison_tick": 1.5},
    checks=(domination_hills_check,),
    explore_only="a Domination run waits out real hill flips (about 20 s): it would be the CI job's longest chunk",
))

scenario(Scenario(
    name="field-1206-mixed", mode="tdm", nodes=12, steps=50, finish="end", kits=True, backhaul_nodes=(1, 7),
    doc="The 2026-12-06 field on twelve kits: phones leave the Wi-Fi in groups and come back late (some after the "
        "whistle), guns lock early and recover, MC's LAN address moves, two phones play over the backhaul.",
    weights={**FIELD_MIX, "mc_restart": 0.3},
    config={**STUN, "scoring": {"frag_limit": 25, "win_by": "kills"}},
    checks=(kills_winner_check,), ci_seeds=(1,),
))

scenario(Scenario(
    name="field-1206-identity", mode="tdm", nodes=12, steps=40, finish="end", kits=True, trust=True,
    doc="MC's identity changes between matches (F697: no install secret): the phones joined the old MC, every proof "
        "fails, each phone enrols again, and the match plays. A second change in the middle of the match too.",
    setup_script=[{"name": "field_join", "params": {}}, {"name": "mc_new_identity", "params": {}}],
    weights={**FIELD_MIX, "mc_new_identity": 0.4, "lan_move": 0},
    config={"scoring": {"frag_limit": 25, "win_by": "kills"}},
    ci_seeds=(1,),
))

# The field's order of trouble, scripted (no RNG): a gun locks in the first seconds and recovers; three phones walk
# out of Wi-Fi together while the match goes on; MC's address moves; END comes while the three are still out, and
# they sync after the whistle (CONNECT AND SYNC).
_FIELD_SCRIPT = [
    {"name": "kit_shot", "params": {"shooter": 0, "victim": 1, "slot": 0, "rounds": 3}},
    {"name": "gun_lock", "params": {"node": 2}},
    {"name": "kit_shot", "params": {"shooter": 3, "victim": 4, "slot": 0, "rounds": 6}},
    {"name": "gun_recover", "params": {"node": 2}},
    {"name": "respawn", "params": {"node": 2}},
    {"name": "wifi_exodus", "params": {"nodes": [5, 6, 9]}},
    {"name": "kit_shot", "params": {"shooter": 5, "victim": 0, "slot": 0, "rounds": 6}},
    {"name": "kit_shot", "params": {"shooter": 2, "victim": 6, "slot": 0, "rounds": 6}},
    {"name": "lan_move", "params": {"host": "192.168.8.20"}},
    {"name": "kit_shot", "params": {"shooter": 9, "victim": 10, "slot": 0, "rounds": 6}},
    {"name": "end", "params": {}},
]

scenario(Scenario(
    name="field-1206-script", mode="tdm", nodes=12, kits=True, backhaul_nodes=(7,),
    doc="Field 2026-12-06 as one script: an early gun lock and its recovery, three phones out of Wi-Fi together, "
        "MC's address moving, and END while the three are out; they sync after the whistle.",
    script=_FIELD_SCRIPT, config={"scoring": {"frag_limit": 40, "win_by": "kills"}}, ci_seeds=(1,),
))

# Scale: explore-only. They hunt MC slowness and ordering faults with a full field.
TWENTY = "twenty nodes: a full field for `explore`, too slow for the CI job"
scenario(Scenario(
    name="tdm-20p-field", mode="tdm", nodes=20, steps=70, finish="end", kits=True, backhaul_nodes=(3, 11),
    doc="Twenty players on real kits through the 2026-12-06 field faults: MC acknowledges quickly and loses nothing.",
    weights=FIELD_MIX, config={**STUN, "scoring": {"frag_limit": 50, "win_by": "kills"}},
    checks=(kills_winner_check, _mc_kept_up), explore_only=TWENTY,
))

scenario(Scenario(
    name="ffa-20p-kits", mode="ffa", nodes=20, steps=70, finish="time", kits=True,
    doc="Free for all at twenty on real kits, ended by the whistle.",
    weights={**KIT_MIX, "kit_self_bounce": 2, "wifi_exodus": 0.8},
    config={"teams": FFA_TEAMS, "scoring": {"frag_limit": 15, "win_by": "kills"}},
    checks=(kills_winner_check, _mc_kept_up), explore_only=TWENTY,
))

scenario(Scenario(
    name="koth-20p-stations", mode="koth", nodes=20, steps=60, finish="end", kits=True, real_stations=True,
    doc="KOTH at twenty with the real Stick hill, phone reports and heavy pickups, through the field faults.",
    setup_script=_KOTH_SETUP,
    weights={**FIELD_MIX, "possession": 3, "possession_station": 3, "kit_pickup": 1.5, "powerup_reset": 0.8},
    checks=(koth_winner_check, _mc_kept_up), explore_only=TWENTY,
))

# F703 (brx-chaos-10p, 2026-12-08): a resumed MC never sets `lobby_pushed`, so a player who joins after an MC restart in
# play gets the match's `start` in the welcome but no config and no frames (`_hydrate`, the `_bind` hot join). The phone
# then goes live with no head on its gun. Found by `explore` on every kit scenario with `late_join` and `mc_restart`.
scenario(Scenario(
    name="late-join-after-restart", mode="tdm", nodes=10, kits=True,
    doc="A player joins after MC restarted in the middle of the match: the welcome must carry the frames.",
    script=[
        {"name": "kit_shot", "params": {"shooter": 0, "victim": 1, "slot": 0, "rounds": 2}},
        {"name": "mc_restart", "params": {}},
        {"name": "late_join", "params": {}},
        {"name": "kit_shot", "params": {"shooter": 10, "victim": 1, "slot": 0, "rounds": 1}},
        {"name": "end", "params": {}},
    ],
    config={"scoring": {"frag_limit": 40, "win_by": "kills"}}, ci_seeds=(1,),
    xfail="F703: a late joiner after an MC restart in play gets a start but no frames",
    xfail_invariant="kit_damage_matches_compile",
))
