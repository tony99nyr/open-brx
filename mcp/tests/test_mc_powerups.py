"""A56 / S58 (docs/spec/powerups.md): powerup stations, MC side.

Powerups are ON by default (F372, Tony 2026-09-25); `--no-powerups` is the opt-out and `--powerups` is kept as
a no-op so an old command line still works. The item presets (`GET /api/powerups`, `item_preset` on the station
PUT), the compile (pickup weapons armed EMPTY in spare slots 2 and 3, out of the ALT cycle), the `pickup` fact
(stored, never scored) and the Halo spawn schedule on MC's own match clock (`station_update` to the station).
Every behaviour test carries a control on the same path: powerups off, or the state before the change.
"""
from __future__ import annotations

from _session import scorer_of
from _session import head_of
import argparse
import random
import re

from brx_mcp.mc import envelope as E
from brx_mcp.mc import powerups as PU
from brx_mcp.mc.compile import Compiler, WeaponCatalog
from brx_mcp.mc.fakes import FakeArmory, FakeNet, demo_armory
from brx_mcp.mc.state import Session
from _powerups import PowerupClock, powerup_action, powerup_feed, powerup_live, powerup_pickup, powerup_session, powerup_station


def _pushed(s, kind, nid=None):
    return [b for n, k, b in s.net.pushed if k == kind and (nid is None or n == nid)]


def _refused(fn, *words):
    try:
        fn()
    except ValueError as e:
        msg = str(e)
        for w in words:
            assert w in msg, f"{w!r} not in {msg!r}"
        return msg
    raise AssertionError("not refused")


# --------------------------------------------------------------------------- defaults
def test_the_three_presets_expand_from_the_named_defaults():
    cat = WeaponCatalog()
    view = PU.presets_view(True, cat)
    assert view["enabled"] is True
    by = {p["preset"]: p["item"] for p in view["presets"]}
    assert list(by) == ["rockets", "rail_gun", "overshield", "ammo"]
    assert by["rockets"]["weapon_id"] == "rocket_launcher" and by["rail_gun"]["weapon_id"] == "rail_gun"
    # charges = the weapon's COMPILED magazine, read from the catalogue, never a literal
    assert by["rockets"]["charges"] == cat.spawn_ammo("rocket_launcher")[0] == 2
    assert by["rail_gun"]["charges"] == cat.spawn_ammo("rail_gun")[0]
    for k in ("rockets", "rail_gun"):
        assert by[k]["kind"] == "weapon" and by[k]["spawn_every_s"] == 120 and by[k]["first_at_s"] == 120
        assert "amount" not in by[k]
    o = by["overshield"]
    assert o == {**o, "kind": "overshield", "amount": 75, "spawn_every_s": 60, "first_at_s": 60}
    assert "weapon_id" not in o and "charges" not in o
    for item in by.values():
        assert 1 <= len(item["name"]) <= 12 and re.fullmatch(r"#[0-9a-f]{6}", item["color"])
        assert 1 <= item["spawn_every_s"] <= 255
    # the still-to-confirm defaults are named constants the phone mirrors
    assert PU.LOST_AT_DEATH is True and PU.WEAPON_PICKUP_SWAPS is True
    assert PU.OVERSHIELD_AMOUNT == 75 and PU.OVERSHIELD_DECAY_PER_S == 0 and PU.OVERSHIELD_REGEN is False
    assert PU.PICKUP_SLOTS == (2, 3)
    # CONTROL: the flag rides through, the presets do not depend on it
    assert PU.presets_view(False, cat)["enabled"] is False
    assert PU.presets_view(False, cat)["presets"] == view["presets"]


def test_the_cli_defaults_powerups_on_and_no_powerups_is_the_opt_out():
    """F372: no flag needed to grant items; `--no-powerups` is the opt-out; `--powerups` is a harmless no-op."""
    from brx_mcp.mc import __main__ as M
    args = M.parser().parse_args([])
    assert args.powerups is False and args.no_powerups is False, "no flag typed"
    assert M.parser().parse_args(["--powerups"]).powerups is True          # accepted, but changes nothing (see build())
    assert M.parser().parse_args(["--no-powerups"]).no_powerups is True
    # CONTROL: a bare Session() (no CLI in the picture at all) also starts with powerups on
    s = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()))
    assert s.powerups_enabled is True, "a Session is built with powerups ON"
    assert s.powerups_view()["enabled"] is True
    s.powerups_enabled = False
    assert s.powerups_view()["enabled"] is False


def test_build_carries_no_powerups_to_the_session_and_ignores_the_old_flag():
    import os
    import shutil
    import tempfile
    from brx_mcp.mc import __main__ as M
    tmp = tempfile.mkdtemp(prefix="brx-mc-powerups-test-")
    had, old = "BRX_MC_DIR" in os.environ, os.environ.get("BRX_MC_DIR")
    os.environ["BRX_MC_DIR"] = tmp
    try:
        base = ["--fake-net", "--ephemeral", "--no-auth", "--port", "0", "--ws-port", "0"]
        for extra, want in ((base, True), (base + ["--powerups"], True), (base + ["--no-powerups"], False)):
            args = M.parser().parse_args(extra)
            session, _net, _extra = M.build(argparse.Namespace(**vars(args)))
            assert session.powerups_enabled is want, extra
    finally:
        if had:
            os.environ["BRX_MC_DIR"] = old or ""
        else:
            os.environ.pop("BRX_MC_DIR", None)
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- the PUT
def test_item_preset_is_refused_with_the_flag_off():
    s, _ = powerup_session(powerups=False)
    s.net.simulate_utility_hello("u1")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets"}),
             "--no-powerups")
    assert s.stations["u1"]["assigned"] is None
    # CONTROL: the same station without an item is still accepted with the flag off
    assert s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5})["assigned"]["id"] == 5


def test_item_preset_validation():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    _refused(lambda: s.set_station("u1", {"kind": "respawn", "team": "any", "id": 5, "item_preset": "rockets"}),
             "powerup")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "bfg"}),
             "rockets", "rail_gun", "overshield", "ammo")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": 3}),
             "item_preset")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5,
                                          "item": {"kind": "overshield", "amount": 999}}), "item_preset")
    assert s.stations["u1"]["assigned"] is None
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets"})
    assert v["assigned"]["item"] == PU.expand("rockets", WeaponCatalog())


def test_item_preset_is_refused_in_play():
    s, _ = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    s.push_config(force=True)
    s.start(runway_s=3, force=True)
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets"}),
             "ARMED")
    assert s.stations["u1"]["assigned"]["item"]["kind"] == "overshield", "locked for the match"


def test_get_api_powerups():
    try:
        import httpx  # noqa: F401
        from starlette.testclient import TestClient
    except Exception:
        return
    from brx_mcp.mc.api import create_app
    s, _ = powerup_session(powerups=False)
    c = TestClient(create_app(s))
    r = c.get("/api/powerups")
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert [p["preset"] for p in r.json()["presets"]] == ["rockets", "rail_gun", "overshield", "ammo"]
    s.net.simulate_utility_hello("u1")
    r = c.put("/api/stations/u1", json={"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets"})
    assert r.status_code == 400 and "--no-powerups" in r.json()["error"]
    s.powerups_enabled = True
    assert c.get("/api/powerups").json()["enabled"] is True
    r = c.put("/api/stations/u1", json={"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets"})
    assert r.status_code == 200 and r.json()["assigned"]["item"]["weapon_id"] == "rocket_launcher"


# --------------------------------------------------------------------------- per-station overrides (S-powerup-overrides, 2026-09-28)
def test_overrides_omitted_gives_exactly_todays_item():
    """The whole point of "optional": a PUT with no charges/amount/spawn_every_s is untouched."""
    s, _ = powerup_session()
    v = powerup_station(s, "u1", 5, "rockets")
    assert v["assigned"]["item"] == PU.expand("rockets", WeaponCatalog())
    v2 = powerup_station(s, "u2", 6, "overshield")
    assert v2["assigned"]["item"] == PU.expand("overshield", WeaponCatalog())


def test_charges_override_applies_and_is_range_checked():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3})
    assert v["assigned"]["item"]["charges"] == 3
    assert v["assigned"]["item"]["first_at_s"] == 120, "only charges moved"
    for bad in (0, 5, -1, "3", True, 2.5):
        _refused(lambda bad=bad: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": bad}),
                 "CHARGES", "1-4")
    assert s.stations["u1"]["assigned"]["item"]["charges"] == 3, "a refused PUT changes nothing"


def test_amount_override_applies_and_is_range_checked():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "overshield", "amount": 100})
    assert v["assigned"]["item"]["amount"] == 100
    for bad in (10, 175, 30, -25, "100", True):
        _refused(lambda bad=bad: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "overshield", "amount": bad}),
                 "AMOUNT", "25-150")


def test_spawn_every_s_override_applies_and_first_at_s_follows_it():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    s.net.simulate_utility_hello("u2")
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "spawn_every_s": 90})
    assert v["assigned"]["item"]["spawn_every_s"] == 90 and v["assigned"]["item"]["first_at_s"] == 90
    v2 = s.set_station("u2", {"kind": "powerup", "team": "any", "id": 6, "item_preset": "overshield", "spawn_every_s": 30})
    assert v2["assigned"]["item"]["spawn_every_s"] == 30 and v2["assigned"]["item"]["first_at_s"] == 30
    for bad in (20, 270, 300, 45, 0, -30, "90", True):   # 240 is the ceiling: the StickS3's one-byte field
        _refused(lambda bad=bad: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "spawn_every_s": bad}),
                 "RESPAWN", "30-240")


def test_a_field_that_does_not_apply_to_the_item_is_refused():
    """charges on the overshield, amount on a weapon: neighbouring-field refusals, e.g. amount on Rockets."""
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    s.net.simulate_utility_hello("u2")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "amount": 100}),
             "AMOUNT", "OVERSHIELD")
    _refused(lambda: s.set_station("u2", {"kind": "powerup", "team": "any", "id": 6, "item_preset": "overshield", "charges": 3}),
             "CHARGES", "WEAPON")
    assert s.stations.get("u1", {}).get("assigned") is None, "the refused PUT never assigned the station"


def test_an_override_with_no_item_preset_is_refused():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "charges": 3}), "CHARGES", "item_preset")
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "spawn_every_s": 90}), "SPAWN_EVERY_S", "item_preset")
    assert s.stations.get("u1", {}).get("assigned") is None


def test_changing_only_item_preset_does_not_carry_overrides_forward():
    """Chosen rule (docs/spec/powerups.md "Per-station overrides"): `set_station` is a stateless full replace,
    exactly like it already is for kind/team/threshold/item_preset itself. An override not resent in THIS
    request falls back to the NEW preset's own default, never to what the old assignment held -- the console
    is the one that resends a kept value (Items.tsx `apply()`)."""
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3, "spawn_every_s": 90})
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "overshield"})
    assert v["assigned"]["item"] == PU.expand("overshield", WeaponCatalog()), "back to the overshield's own defaults, nothing carried over"


def test_overrides_flow_into_station_config_and_config_stations():
    s, _ = powerup_session()
    powerup_station(s, "u1", 5)
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3, "spawn_every_s": 90})
    assert v["assigned"]["item"]["charges"] == 3
    s.push_config(force=True)
    body = _pushed(s, "station_config", "u1")[-1]
    assert body["item"]["charges"] == 3 and body["item"]["spawn_every_s"] == 90
    wire = s._wire_config()
    row = next(r for r in wire["stations"] if r["id"] == 5)
    assert row["item"]["charges"] == 3 and row["item"]["spawn_every_s"] == 90


def test_overrides_survive_an_mc_restart():
    """A restart re-reads the assignment dict verbatim (`restore_snapshot`): the override rides the same
    `assigned.item` the un-overridden preset already did before this change."""
    import pathlib
    import tempfile
    s, clock = powerup_session()
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s.net.simulate_utility_hello("u1")
    s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3})
    s._persist_last = 0.0
    s._persist()
    s2 = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()), now_ms=clock, voice_rng=random.Random(7))
    s2.powerups_enabled = True
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot()
    assert s2.stations["u1"]["assigned"]["item"]["charges"] == 3


def test_an_override_cannot_bypass_the_hidden_weapon_or_two_weapon_rules():
    """The hidden-weapon and two-different-weapon rules are enforced on `weapon_id`, which no override field
    ever names (`apply_overrides` only reads charges/amount/spawn_every_s) -- an unknown `weapon_id` in the
    body is silently dropped, same as every other unknown key `set_station` does not read."""
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    s.net.simulate_utility_hello("u2")
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets",
                              "charges": 3, "weapon_id": "stinger"})   # stinger is a HIDDEN weapon (weapons.json)
    assert v["assigned"]["item"]["weapon_id"] == "rocket_launcher", "the preset's own weapon, never the smuggled one"
    # CONTROL: the two-weapon-station rule still runs on the merged (overridden) item, unaffected by the override
    v2 = s.set_station("u2", {"kind": "powerup", "team": "any", "id": 6, "item_preset": "rail_gun", "charges": 4})
    assert v2["assigned"]["item"]["charges"] == 4
    assert {r["weapon_id"] for r in s._powerup_slots()} == {"rocket_launcher", "rail_gun"}


def test_range_only_edit_in_play_keeps_a_stored_override_untouched():
    """A67 `_set_station_range_only`: a threshold-only PUT that also resends the SAME item (preset + overrides)
    is allowed even ARMED/LIVE; one that also changes an override is not range-only and is refused in play,
    exactly like a kind/item_preset change already was."""
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3})
    s.push_config(force=True)
    s.start(runway_s=3, force=True)
    # same item, only the threshold moves: allowed in ARMED
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 3, "threshold": -60})
    assert v["assigned"]["threshold"] == -60 and v["assigned"]["item"]["charges"] == 3
    # the override itself moves: refused in ARMED, same words as any other item change in play
    _refused(lambda: s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5, "item_preset": "rockets", "charges": 2, "threshold": -60}),
             "ARMED")
    assert s.stations["u1"]["assigned"]["item"]["charges"] == 3, "the refused PUT changed nothing"


# --------------------------------------------------------------------------- compile
def _frames(s):
    return {pid: b for pid, b in s.bundles.items()}


def test_flag_off_compiles_nothing_new_even_with_a_stored_item():
    """A restored snapshot can carry an item into a run started WITH --no-powerups: it must be inert."""
    base, _ = powerup_session(powerups=False)
    base.push_config(force=True)
    s, _ = powerup_session(powerups=False)
    s.net.simulate_utility_hello("u1")
    s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5})
    s.stations["u1"]["assigned"]["item"] = PU.expand("rockets", WeaponCatalog())   # as a restored snapshot would
    s.push_config(force=True)
    for b, ref in zip(s.bundles.values(), base.bundles.values(), strict=True):   # same roster order, new ids
        for part in ("head", "spawn", "revive"):
            assert b[part] == ref[part], f"{part} moved with the flag off"
    wire = s._wire_config()
    assert "powerups" not in wire
    assert wire["stations"] == [{"id": 5, "kind": "powerup"}], "no item rides with the flag off"
    body = _pushed(s, "station_config", "u1")[-1]
    assert "item" not in body


def test_flag_on_arms_the_pickup_weapons_empty_in_slots_2_then_3():
    off, _ = powerup_session(powerups=True)
    off.push_config(force=True)                         # CONTROL: flag on, no item station
    s, _ = powerup_session(powerups=True)
    powerup_station(s, "u1", 5, "rockets")
    powerup_station(s, "u2", 6, "rail_gun")
    powerup_station(s, "u3", 7, "overshield")
    powerup_station(s, "u4", 8, "rockets")                      # the same weapon shares its slot
    s.push_config(force=True)
    wire = s._wire_config()
    assert wire["powerups"] == [{"weapon_id": "rocket_launcher", "slot": 2}, {"weapon_id": "rail_gun", "slot": 3}]
    items = {r["id"]: r.get("item") for r in wire["stations"]}
    assert items[5]["weapon_id"] == "rocket_launcher" and items[7]["kind"] == "overshield"
    cat = Compiler().catalog
    for b, ctrl_b in zip(s.bundles.values(), off.bundles.values(), strict=True):
        head = b["head"]
        assert any(f.startswith("$WEAP,2,") for f in head) and any(f.startswith("$WEAP,3,") for f in head)
        weap2 = next(f for f in head if f.startswith("$WEAP,2,"))
        assert weap2.split(",")[2:] == cat.resolve("rocket_launcher", 2, environment=s.config.get("environment")).split(",")[2:], "its normal $WEAP tokens"
        for part in ("spawn", "revive"):
            assert "$AMMO,2,0,0,1,*" in b[part] and "$AMMO,3,0,0,1,*" in b[part], f"{part}: empty magazine"
        # the ALT row is unchanged: the pickup slots are out of the cycle
        alt = [f for f in head if f.startswith("$BMAP,1,")]
        assert alt == [f for f in ctrl_b["head"] if f.startswith("$BMAP,1,")]
        assert not any(",2,99" in f or ",2,3," in f for f in alt)
        # everything the control head had is still there, in order
        ctrl = ctrl_b["head"]
        assert [f for f in head if not f.startswith("$WEAP,2,") and not f.startswith("$WEAP,3,")
                and not f.startswith("$SIR")] == [f for f in ctrl if not f.startswith("$SIR")]
    # every station's config carries its own item
    assert _pushed(s, "station_config", "u2")[-1]["item"]["weapon_id"] == "rail_gun"
    assert "powerups" not in off._wire_config()


def test_an_overshield_alone_needs_no_slot():
    s, _ = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    s.push_config(force=True)
    assert "powerups" not in s._wire_config()
    assert not any(f.startswith("$WEAP,2,") for b in s.bundles.values() for f in b["head"])


def test_compile_reads_config_powerups():
    c = Compiler()
    s, _ = powerup_session(powerups=False)
    p = next(iter(s.players.values()))
    plain = c.compile(s.config, p, s.teams)
    armed = c.compile({**s.config, "powerups": [{"weapon_id": "rail_gun", "slot": 2}]}, p, s.teams,
                      plan=c.hit_plan(list(s.players.values()) + [{"player_id": "_pu", "loadout": {
                          "weapons": [{"weapon_id": "rail_gun"}]}}]))
    assert not any(f.startswith("$WEAP,2,") for f in plain["head"]) and "$AMMO,2,0,0,1,*" not in plain["spawn"]
    assert any(f.startswith("$WEAP,2,") for f in armed["head"]) and "$AMMO,2,0,0,1,*" in armed["spawn"]
    try:
        c.compile({**s.config, "powerups": [{"weapon_id": "rail_gun", "slot": 1}]}, p, s.teams)
        raise AssertionError("slot 1 accepted for a pickup")
    except ValueError:
        pass


def test_adding_an_item_after_the_lobby_push_recompiles_every_gun():
    s, _ = powerup_session()
    s.push_config(force=True)
    assert not any(f.startswith("$WEAP,2,") for b in s.bundles.values() for f in b["head"])
    s.net.pushed.clear()
    powerup_station(s, "u1", 5, "rockets")
    assert all(any(f.startswith("$WEAP,2,") for f in b["head"]) for b in s.bundles.values())
    cfgs = _pushed(s, "config")
    assert cfgs and all(c["config"].get("powerups") for c in cfgs)
    assert all(any(f.startswith("$WEAP,2,") for f in c["frames"]["head"]) for c in cfgs)


# --------------------------------------------------------------------------- the pickup fact
def test_the_pickup_fact_is_a_valid_persisted_event():
    ev = {"type": "pickup", "t": 1_800_000_000_000, "match_id": "m", "node_id": "n", "player_id": "p",
          "station_id": 5, "item_kind": "weapon", "weapon_id": "rocket_launcher"}
    assert E.validate_event(ev)["station_id"] == 5
    try:
        E.validate_event({k: v for k, v in ev.items() if k != "station_id"})
        raise AssertionError("pickup without station_id accepted")
    except E.EnvelopeError as e:
        assert e.reason == "bad_event"


def test_the_halo_schedule_on_the_match_clock():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    s.net.pushed.clear()
    go = powerup_live(s, clock, runway_s=3)
    # at arm time the station hears: nothing there, first spawn 60 s after go-live
    up = _pushed(s, "station_update", "u1")
    assert up == [{"id": 5, "available": False, "next_spawn_in_ms": 3000 + 60_000}]
    view = s._station_view("u1")
    assert view["item_available"] is False and view["next_spawn_at_ms"] == go + 60_000
    clock.t = go + 59_000; s.tick()
    assert len(_pushed(s, "station_update", "u1")) == 1, "CONTROL: nothing before the spawn time"
    clock.t = go + 60_000; s.tick()
    # the time to the NEXT spawn instant rides even while the item is there: the station counts down itself
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": True, "next_spawn_in_ms": 60_000}
    assert s._station_view("u1")["item_available"] is True
    assert s._station_view("u1")["next_spawn_at_ms"] == go + 120_000
    # untaken through the next spawn time: it never stacks, it just stays
    clock.t = go + 120_500; s.tick()
    assert s._station_view("u1")["item_available"] is True
    # a pickup at 2:10 empties it until the next spawn time on the schedule (3:00), not 2:10 + 60
    clock.t = go + 130_000
    powerup_pickup(s, clock, 5)
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": False, "next_spawn_in_ms": 50_000}
    view = s._station_view("u1")
    assert view["item_available"] is False and view["next_spawn_at_ms"] == go + 180_000
    # a second player's pickup of the SAME (already taken) item changes nothing and is not re-sent
    n = len(_pushed(s, "station_update", "u1"))
    powerup_pickup(s, clock, 5, nid="phone-1", seq=1)
    assert len(_pushed(s, "station_update", "u1")) == n
    clock.t = go + 180_000; s.tick()
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": True, "next_spawn_in_ms": 60_000}


def test_a_reconnecting_station_is_told_its_current_state():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "rockets")
    go = powerup_live(s, clock)
    clock.t = go + 125_000; s.tick()
    s.net.pushed.clear()
    s.net.simulate_utility_hello("u1")               # the phone rebooted
    assert _pushed(s, "station_config", "u1"), "re-armed as before"
    assert _pushed(s, "station_update", "u1") == [{"id": 5, "available": True, "next_spawn_in_ms": 115_000}]
    powerup_pickup(s, clock, 5, kind="weapon", weapon_id="rocket_launcher")
    s.net.pushed.clear()
    clock.t = go + 200_000
    s.net.simulate_utility_hello("u1")
    assert _pushed(s, "station_update", "u1") == [{"id": 5, "available": False, "next_spawn_in_ms": 40_000}]


def test_no_schedule_and_no_update_with_the_flag_off():
    s, clock = powerup_session(powerups=False)
    s.net.simulate_utility_hello("u1")
    s.set_station("u1", {"kind": "powerup", "team": "any", "id": 5})
    s.stations["u1"]["assigned"]["item"] = PU.expand("overshield", WeaponCatalog())
    go = powerup_live(s, clock)
    clock.t = go + 60_000; s.tick()
    assert _pushed(s, "station_update") == []
    assert "item_available" not in s._station_view("u1")


def test_pickup_is_stored_and_never_scored():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    logged = []
    real_log = s._log
    s._log = lambda nid, kind, body, t, seq=None, parked=False: (logged.append((kind, body)),
                                                                 real_log(nid, kind, body, t, seq, parked))
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    def stats():
        return {pid: {k: getattr(st, k, None) for k in type(st).__slots__} for pid, st in scorer_of(s).stats.items()}
    before = stats()
    feed = len(scorer_of(s).hits_log)
    powerup_pickup(s, clock, 5)
    assert [k for k, _ in logged] == ["pickup"], logged
    assert stats() == before, "a pickup moved a score"
    assert len(scorer_of(s).hits_log) == feed
    # the batch path too
    logged.clear()
    clock.t = go + 121_000; s.tick()
    p = s.players[s.node_player["phone-1"]]
    s.ingest_batch("phone-1", [{"type": "pickup", "t": clock.t, "match_id": head_of(s)["match_id"],
                                "node_id": "phone-1", "player_id": p["player_id"], "station_id": 5,
                                "item_kind": "overshield", "seq": 3}], clock.t)
    assert [k for k, _ in logged] == ["pickup"]
    assert s._station_view("u1")["item_available"] is False


# --------------------------------------------------------------------------- station_action (the station's uplink)
def test_station_action_is_a_node_kind_with_required_fields():
    from brx_mcp.mc.types import NODE_KINDS, StationAction  # noqa: F401
    assert "station_action" in NODE_KINDS
    env = E.make_envelope("station_action", {"id": 5, "action": "reset", "t": 1_800_000_000_000})
    assert E.decode(E.encode(env), direction="node")["body"]["action"] == "reset"
    try:
        E.validate(E.make_envelope("station_action", {"id": 5}), direction="node")
        raise AssertionError("station_action without an action was accepted")
    except E.EnvelopeError as e:
        assert e.reason == "missing_field", e.reason


def test_operator_reset_from_the_station_makes_the_item_available_now_on_the_fixed_schedule():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 70_000; s.tick()
    powerup_pickup(s, clock, 5)
    assert s._station_view("u1")["item_available"] is False
    clock.t = go + 80_000
    powerup_action(s, clock, "u1", 5, "reset")
    # `reset: true` tells the station this is an operator reset, not a re-send of a spawn it already awarded
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": True, "next_spawn_in_ms": 40_000, "reset": True}
    assert s._station_view("u1")["item_available"] is True
    assert "OPERATOR RESET · STATION #5" in powerup_feed(s)
    # the pickup the player made BEFORE the reset, replayed late from its outbox, does not take the new item
    p = s.players[s.node_player["phone-0"]]
    s.net.simulate_batch("phone-0", [{"type": "pickup", "t": go + 70_000, "match_id": head_of(s)["match_id"],
                                      "node_id": "phone-0", "player_id": p["player_id"], "station_id": 5,
                                      "item_kind": "overshield", "seq": 9}], clock.t)
    assert s._station_view("u1")["item_available"] is True
    # no restart and no stacking: the next spawn is still 2:00
    clock.t = go + 120_000; s.tick()
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": True, "next_spawn_in_ms": 60_000}
    # CONTROL: a reset naming another station's id changes nothing here
    powerup_pickup(s, clock, 5, seq=10)
    powerup_action(s, clock, "u1", 99, "reset")
    assert s._station_view("u1")["item_available"] is False


def test_f484_a_pickup_of_an_item_restored_before_the_first_spawn_is_taken():
    """F484: a preset's first spawn is one interval after go-live. An item the operator restores BEFORE that has the
    first spawn (index 0) as its next spawn, so the phone's countdown names index 0. MC used to refuse any index
    below 1, and the real take was lost."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 10_000
    powerup_action(s, clock, "u1", 5, "reset")
    assert s._station_view("u1")["item_available"] is True, "control: the restore put the item on the shelf"
    clock.t = go + 15_000
    powerup_pickup(s, clock, 5, seq=2, next_spawn_in_s=45)       # first spawn at go + 60 s
    assert s._station_view("u1")["item_available"] is False, "the take names spawn 0 and counts"
    assert len([x for x in powerup_feed(s) if "TOOK" in x]) == 1


def test_f484_a_late_fact_about_the_pre_first_spawn_item_never_takes_a_later_spawn():
    """F484 control: after the first spawn, a late fact naming spawn 0 (the restored item before it) books nothing
    and leaves the current item on the shelf (F454: a late phone fact never steals)."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 10_000
    powerup_action(s, clock, "u1", 5, "reset")
    clock.t = go + 61_000; s.tick()                       # spawn 0 is on the shelf
    p = s.players[s.node_player["phone-0"]]
    s.net.simulate_event("phone-0", {"type": "pickup", "t": go + 15_000, "match_id": head_of(s)["match_id"],
                                     "node_id": "phone-0", "player_id": p["player_id"], "station_id": 5,
                                     "item_kind": "overshield", "seq": 3, "next_spawn_in_s": 45}, clock.t)
    assert s._station_view("u1")["item_available"] is True, "a late fact about the restored item does not take spawn 0"
    assert [x for x in powerup_feed(s) if "TOOK" in x] == [], "and writes no TOOK line"


def test_console_reset_route_and_its_refusals():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "rockets")
    _refused(lambda: s.reset_station("u1"), "armed or live")
    go = powerup_live(s, clock)
    clock.t = go + 1_000
    s.reset_station("u1")
    assert _pushed(s, "station_update", "u1")[-1] == {"id": 5, "available": True, "next_spawn_in_ms": 119_000, "reset": True}
    assert "OPERATOR RESET · STATION #5" in powerup_feed(s)
    off, clock2 = powerup_session(powerups=False)
    off.net.simulate_utility_hello("u1")
    off.set_station("u1", {"kind": "powerup", "team": "any", "id": 5})
    powerup_live(off, clock2)
    _refused(lambda: off.reset_station("u1"), "--no-powerups")
    try:
        import httpx  # noqa: F401
        from starlette.testclient import TestClient
    except Exception:
        return
    from brx_mcp.mc.api import create_app
    c = TestClient(create_app(s))
    assert c.post("/api/stations/u1/reset").status_code == 200
    assert c.post("/api/stations/nope/reset").status_code == 404
    assert c.post("/api/stations/u1/reset").json()["ok"] is True
    r = TestClient(create_app(off)).post("/api/stations/u1/reset")
    assert r.status_code == 400 and "--no-powerups" in r.json()["error"]


def test_taken_records_the_winner_and_dedupes_against_the_pickup_fact():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "rockets")
    go = powerup_live(s, clock)
    clock.t = go + 121_000; s.tick()
    p0 = s.players[s.node_player["phone-0"]]
    n = len(_pushed(s, "station_update", "u1"))
    powerup_action(s, clock, "u1", 5, "taken", player_num=p0["player_num"])
    v = s._station_view("u1")
    assert v["item_available"] is False and v["taken_by"] == p0["player_num"]
    line = f"{p0['display']} TOOK ROCKETS · STATION #5"
    assert powerup_feed(s).count(line) == 1
    assert len(_pushed(s, "station_update", "u1")) == n + 1
    # the player's own pickup fact for the same spawn is a no-op: no second line, no second update
    powerup_pickup(s, clock, 5, kind="weapon", weapon_id="rocket_launcher")
    assert powerup_feed(s).count(line) == 1 and len(_pushed(s, "station_update", "u1")) == n + 1
    # cleared at the next spawn
    clock.t = go + 240_000; s.tick()
    assert "taken_by" not in s._station_view("u1") and s._station_view("u1")["item_available"] is True
    # the other order: the pickup first writes the same line, then `taken` is the no-op
    powerup_pickup(s, clock, 5, kind="weapon", weapon_id="rocket_launcher", seq=2)
    assert powerup_feed(s).count(line) == 2 and s._station_view("u1")["taken_by"] == p0["player_num"]
    m = len(_pushed(s, "station_update", "u1"))
    p1 = s.players[s.node_player["phone-1"]]
    powerup_action(s, clock, "u1", 5, "taken", player_num=p1["player_num"])
    # F454: the station's word wins over a phone's earlier fact, with one TOOK line and no new update
    assert s._station_view("u1")["taken_by"] == p1["player_num"], "the station's report corrects the phone's fact"
    assert len(_pushed(s, "station_update", "u1")) == m
    assert powerup_feed(s).count(line) == 1 and f"{p1['display']} TOOK ROCKETS · STATION #5" in powerup_feed(s)


# --------------------------------------------------------------------------- polish round 1
def test_a_restart_mid_match_keeps_a_taken_item_taken():
    """M1: the powerup schedule rides in the snapshot and is restored for the SAME match only."""
    import pathlib
    import tempfile
    s, clock = powerup_session()
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    powerup_pickup(s, clock, 5)
    assert s._station_view("u1")["item_available"] is False
    clock.t = go + 70_000
    s._persist_last = 0.0
    s._persist()
    s2 = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()), now_ms=clock, voice_rng=random.Random(7))
    s2.powerups_enabled = True
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot()
    s2.tick()
    assert s2.phase in ("armed", "live") and head_of(s2)["match_id"] == head_of(s)["match_id"]
    s2.net.simulate_utility_hello("u1")
    ups = _pushed(s2, "station_update", "u1")
    assert ups and all(u["available"] is False for u in ups), ups
    assert ups[-1]["next_spawn_in_ms"] == 50_000
    view = s2._station_view("u1")
    assert view["item_available"] is False and view["taken_by"] == s.players[s.node_player["phone-0"]]["player_num"]
    # CONTROL: the next spawn still comes on the fixed schedule
    clock.t = go + 120_000; s2.tick()
    assert _pushed(s2, "station_update", "u1")[-1]["available"] is True


def test_a_station_reconnecting_after_the_match_gets_no_update():
    """M2: RECAP / LOBBY is not the match; the old schedule must not reach the station."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    s.net.pushed.clear()
    s.net.simulate_utility_hello("u1")
    assert _pushed(s, "station_update", "u1"), "CONTROL: in play the reconnect is told"
    s.control("end")
    s.net.pushed.clear()
    s.net.simulate_utility_hello("u1")
    assert _pushed(s, "station_update", "u1") == [], f"phase {s.phase}"
    assert "item_available" not in s._station_view("u1")
    s.finalise_recap()
    s.set_phase("lobby", force=True)
    assert s.phase == "lobby"
    s.net.pushed.clear()
    s.net.simulate_utility_hello("u1")
    assert _pushed(s, "station_update", "u1") == []
    # and a station action out of play does nothing
    powerup_action(s, clock, "u1", 5, "reset")
    assert _pushed(s, "station_update", "u1") == [] and "OPERATOR RESET · STATION #5" not in powerup_feed(s)


def test_review_a_pickup_fact_flushed_after_the_match_changes_nothing():
    """Integration review 2026-09-25 (Low): `_on_pickup` (now PowerupLedger.pickup) had no in-play guard, so a pickup a phone flushed in
    RECAP emptied the station and wrote a TOOK line for a match that was over."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    mid = head_of(s)["match_id"]
    s.control("end")
    s.net.pushed.clear()
    p = s.players[s.node_player["phone-0"]]
    s.net.simulate_event("phone-0", {"type": "pickup", "t": clock.t - 1000, "match_id": mid, "node_id": "phone-0",
                                     "player_id": p["player_id"], "station_id": 5, "item_kind": "overshield",
                                     "seq": 9}, clock.t)
    assert _pushed(s, "station_update", "u1") == [] and not any("TOOK" in t for t in powerup_feed(s))


def test_null_station_pickup_after_live_powerup_release_is_ignored():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    assert s.release_station("u1")
    before = s._station_view("u1")
    s.net.pushed.clear()
    p = s.players[s.node_player["phone-0"]]
    ev = {"type": "pickup", "t": clock.t, "match_id": head_of(s)["match_id"], "node_id": "phone-0",
          "player_id": p["player_id"], "station_id": None, "item_kind": "overshield", "seq": 1}
    s.net.simulate_event("phone-0", ev, clock.t)
    assert s._station_view("u1") == before
    assert _pushed(s, "station_update", "u1") == []
    assert not any("TOOK" in line for line in powerup_feed(s))


def test_a_station_action_naming_another_stations_id_is_refused():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    powerup_station(s, "u2", 6, "rockets")
    go = powerup_live(s, clock)
    clock.t = go + 125_000; s.tick()
    n = len(_pushed(s, "station_update"))
    p0 = s.players[s.node_player["phone-0"]]
    powerup_action(s, clock, "u1", 6, "taken", player_num=p0["player_num"])     # u1 claims u2's item
    assert s._station_view("u2")["item_available"] is True and "taken_by" not in s._station_view("u2")
    assert s._station_view("u1")["item_available"] is True
    assert len(_pushed(s, "station_update")) == n and not any("TOOK" in t for t in powerup_feed(s))
    # CONTROL: the same report from the station that holds id 6 is taken
    powerup_action(s, clock, "u2", 6, "taken", player_num=p0["player_num"])
    assert s._station_view("u2")["item_available"] is False


# --------------------------------------------------------------------------- polish round 2
def test_a_late_taken_report_dates_by_age_ms_and_never_takes_the_next_spawn():
    """A station that awarded spawn k while its link was down flushes the report after MC opened spawn k+1. A Stick
    has no synced clock, so it says how long AGO it awarded (`age_ms`); MC dates it `t_recv - age_ms`, and a report
    older than the current spawn is ignored."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    p0 = s.players[s.node_player["phone-0"]]
    clock.t = go + 70_000; s.tick()          # spawn 1 at 60 s is there
    clock.t = go + 125_000; s.tick()         # spawn 2 at 120 s: still available (MC never heard the take at 70 s)
    assert s._station_view("u1")["item_available"] is True
    powerup_action(s, clock, "u1", 5, "taken", player_num=p0["player_num"], age_ms=55_000)   # awarded at 70 s
    assert s._station_view("u1")["item_available"] is True, "a report of the PREVIOUS spawn must not take this one"
    assert "taken_by" not in s._station_view("u1")
    # CONTROL: a fresh report (age 0) of THIS spawn is taken
    powerup_action(s, clock, "u1", 5, "taken", player_num=p0["player_num"], age_ms=0)
    assert s._station_view("u1")["item_available"] is False


def test_an_invalid_restored_item_is_dropped_with_a_log_line_not_ticked():
    """F331: an item restored from a session snapshot is re-validated. `spawn_every_s: 0` divided by zero (or,
    before the first spawn, hung the catch-up loop) and a missing key raised on every tick; both are dropped."""
    import logging
    for bad in ({"spawn_every_s": 0}, {"first_at_s": None}, {"drop": "spawn_every_s"}, {"name": 7}):
        s, clock = powerup_session()
        powerup_station(s, "u1", 5, "overshield")
        powerup_station(s, "u2", 6, "rockets")                      # CONTROL: a valid item beside it keeps working
        a = s.stations["u1"]["assigned"]
        if "drop" in bad:
            del a["item"][bad["drop"]]
        else:
            a["item"].update(bad)
        records: list[logging.LogRecord] = []
        h = logging.Handler(); h.emit = records.append   # type: ignore[method-assign]
        logging.getLogger("brx.mc").addHandler(h)
        try:
            go = powerup_live(s, clock)
            clock.t = go + 200_000
            s.tick(); s.tick()
        finally:
            logging.getLogger("brx.mc").removeHandler(h)
        assert "item" not in s.stations["u1"]["assigned"], bad
        assert "u1" not in s.powerup_ledger.rows and "u2" in s.powerup_ledger.rows, bad
        assert s._station_view("u2")["item_available"] is True
        msgs = [r.getMessage() for r in records if "invalid" in r.getMessage()]
        assert len(msgs) == 1 and "#5" in msgs[0], msgs


def test_the_hit_plan_carrier_is_the_compilers_own():
    """Polish leftover: `_hit_plan` built the pickup carrier inline, a copy of `Compiler._pickup_carrier`.
    It now calls the compiler's method, so the two cannot drift."""
    s, _clock = powerup_session()
    powerup_station(s, "u1", 5, "rockets")
    seen = []
    orig = Compiler._pickup_carrier
    Compiler._pickup_carrier = staticmethod(lambda pickups: seen.append(list(pickups)) or orig(pickups))  # type: ignore[method-assign]
    try:
        s._pinned_hit_plan = None
        s._hit_plan()
    finally:
        Compiler._pickup_carrier = staticmethod(orig)  # type: ignore[method-assign]
    assert seen == [[{"weapon_id": "rocket_launcher", "slot": 2}]], seen


def test_f403_the_game_brief_names_each_pickup_once_in_station_order():
    s, _ = powerup_session(powerups=True)
    assert "pickups" not in s.game_brief(), "no item station: no PICKUPS line"
    powerup_station(s, "u1", 5, "rockets")
    powerup_station(s, "u2", 6, "overshield")
    powerup_station(s, "u3", 7, "rockets")                      # the same item names once
    pk = s.game_brief()["pickups"]
    assert [p["name"] for p in pk] == ["ROCKETS", "OVERSHIELD"], pk
    assert all(isinstance(p.get("color"), str) and p["color"] for p in pk), pk
    off, _ = powerup_session(powerups=False)
    powerup_station(off, "u1", 5)
    assert "pickups" not in off.game_brief(), "the flag off: items are inert, so no line"


def test_f403_an_item_change_before_the_match_resends_the_brief_to_bound_phones():
    s, _ = powerup_session(powerups=True)
    before = len(_pushed(s, "assign"))
    powerup_station(s, "u1", 5, "rail_gun")
    sent = _pushed(s, "assign")[before:]
    assert sent, "the bound phones got a fresh assign"
    assert all(m["game"].get("pickups") == [{"name": "RAIL GUN", "color": "#22d3ee"}] for m in sent), sent


def test_f403_the_phone_demo_paints_each_item_in_mc_s_own_colour():
    """The HUD stage (app/src/demo.js) is what every storyboard and screen gate renders: its items must carry the
    preset colours MC ships, or Tony reviews the wrong hues (RAIL GUN and OVERSHIELD were swapped until F403)."""
    import re
    from pathlib import Path
    from brx_mcp.mc import powerups as pu
    demo = (Path(__file__).resolve().parents[2] / "app" / "src" / "demo.js").read_text()
    shown = dict(re.findall(r"name: '([A-Z ]+)', color: '(#[0-9a-fA-F]{6})'", demo))
    for row in pu._PRESETS.values():
        assert shown.get(row["name"]) == row["color"], (row["name"], shown.get(row["name"]), row["color"])


def test_f403_a_station_edit_that_leaves_the_pickups_alone_sends_no_assign():
    s, _ = powerup_session(powerups=True)
    powerup_station(s, "u1", 5, "rockets")
    before = len(_pushed(s, "assign"))
    powerup_station(s, "u2", 6, kind="respawn")                  # no item: the PICKUPS line is unchanged
    powerup_station(s, "u3", 7, "rockets")                       # the same item again: still ROCKETS once
    assert len(_pushed(s, "assign")) == before, "no brief change, no assign"
    powerup_station(s, "u4", 8, "overshield")                    # an overshield alone moves no weapon slot, but it IS a new line
    assert len(_pushed(s, "assign")) > before


def test_a_stored_item_is_checked_against_the_advert_byte_not_the_override_range():
    """Polish 2026-09-28: ARMORY's override range is 30-240, but a stored item (a restored session) is only
    refused past what can be sent and scheduled (255), so the narrower range never drops a held item."""
    ok = {**PU.expand("rockets", WeaponCatalog()), "spawn_every_s": 250, "first_at_s": 250}
    assert PU.invalid_reason(ok) is None
    assert "255" in (PU.invalid_reason({**ok, "spawn_every_s": 256}) or "")


def test_f454_a_corrected_taker_pushes_feed_edit_and_ids_survive_a_restore():
    """The console replaces its TOOK row by id: the correction pushes `feed_edit` with the corrected entry, a
    row without an id (an old snapshot) is edited in place without a push, and a restored feed's ids never repeat."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    edits, news = [], []
    s.on_feed_edit(lambda e: edits.append(dict(e)))
    s.on_feed(lambda e: news.append(dict(e)))
    p1 = s.players[s.node_player["phone-1"]]
    powerup_pickup(s, clock, 5)
    took = next(r for r in s.feed if " TOOK " in r["text"])
    assert isinstance(took["id"], int) and [n["id"] for n in news if " TOOK " in n["text"]] == [took["id"]]
    assert edits == [], "CONTROL: a phone's own fact pushes no edit"
    powerup_action(s, clock, "u1", 5, "taken", player_num=p1["player_num"])
    assert len(edits) == 1 and edits[0]["id"] == took["id"] and edits[0]["text"].startswith(f"{p1['display'].upper()} TOOK")
    assert sum(" TOOK " in r["text"] for r in s.feed) == 1
    # ids never repeat after a REAL persist and restore: the counter resumes from the restored feed's maximum
    import pathlib
    import tempfile
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    top = max(r["id"] for r in s.feed)
    s2 = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()), now_ms=clock, voice_rng=random.Random(7))
    s2.powerups_enabled = True
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot()
    assert max(r["id"] for r in s2.feed) == top
    s2._on_feed({"t_match_s": 1, "tag": "X", "kind": "info", "text": "NEXT"})
    assert s2.feed[0]["id"] == top + 1


def test_a_powerup_station_id_must_fit_the_claim_adverts_one_byte():
    """Cross-lane review #7 (MC half): the claim advert carries the station id in ONE byte, so a powerup station id above
    255 would collide with another station's low byte on the Stick and the phones. MC refuses it, in the operator's words;
    a respawn station keeps the full 1..65535."""
    from brx_mcp.mc.types import POWERUP_STATION_ID_MAX
    assert POWERUP_STATION_ID_MAX == 255
    s, clock = powerup_session()
    assert powerup_station(s, "u1", 255, "overshield"), "control: 255 fits"
    try:
        powerup_station(s, "u2", 300, "overshield")
    except ValueError as e:
        assert "255" in str(e) and "POWERUP" in str(e).upper(), str(e)
    else:
        raise AssertionError("a powerup station id of 300 was accepted")
    assert powerup_station(s, "u3", 300, kind="respawn"), "a respawn station keeps the full id range"


def test_a_station_turned_into_a_powerup_takes_a_one_byte_id_by_itself():
    """Cross-lane #7 review: a respawn station holding id 300, changed to a powerup with no id (the console sends none),
    gets a free id within 1..255 instead of an error the operator cannot act on."""
    from brx_mcp.mc.types import POWERUP_STATION_ID_MAX
    s, clock = powerup_session()
    assert powerup_station(s, "u1", 300, kind="respawn")
    s.net.simulate_utility_hello("u1")
    v = s.set_station("u1", {"kind": "powerup", "team": "any", "item_preset": "overshield"})
    sid = (s.station_registry.assignment("u1") or {}).get("id")
    assert v and isinstance(sid, int) and 1 <= sid <= POWERUP_STATION_ID_MAX, sid


def test_a_restored_powerup_station_above_the_one_byte_limit_is_renumbered():
    """Cross-lane #7 review (High): a snapshot from before the limit restored a powerup id of 300 and armed it."""
    from brx_mcp.mc.types import POWERUP_STATION_ID_MAX
    s, clock = powerup_session()
    reg = s.station_registry
    reg.restore({"stations": {"u7": {"kind": "powerup", "team": 255, "id": 300, "threshold": 0, "at": 0}}})
    sid = reg.assignment("u7")["id"]
    assert 1 <= sid <= POWERUP_STATION_ID_MAX, sid


def test_an_evicted_phone_never_takes_a_powerup():
    """0.4.19 polish r3: an evicted node (a stranger, say) still uploads; its pickup must not empty the station."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    assert s._station_view("u1")["item_available"] is True, "control: the item is up"
    ev = {"type": "pickup", "t": clock.t, "match_id": head_of(s)["match_id"], "node_id": "phone-0",
          "player_id": s.node_player["phone-0"], "station_id": 5, "item_kind": "overshield", "seq": 1}
    assert s.evict_node("phone-0")
    s.net.simulate_event("phone-0", ev, clock.t)
    assert s._station_view("u1")["item_available"] is True, "the evicted phone's pickup changes nothing"
    s.ingest_batch("phone-0", [dict(ev, seq=2)], clock.t)
    assert s._station_view("u1")["item_available"] is True, "nor a pickup in a flushed batch"


def test_a_resumed_match_shows_its_powerup_items_before_the_first_tick():
    """brx1's CI red at a501537f (chaos stations-mixed seed 1, the T2 restart guard): the restored schedule was adopted
    only on the first tick after an MC restart, so between the resume and that tick the console showed a powerup
    station with no item state at all (item_available None). The resume now adopts it at once."""
    import pathlib
    import tempfile
    s, clock = powerup_session()
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    powerup_pickup(s, clock, 5)
    assert s._station_view("u1")["item_available"] is False
    clock.t = go + 70_000
    s._persist_last = 0.0
    s._persist()
    s2 = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()), now_ms=clock, voice_rng=random.Random(7))
    s2.powerups_enabled = True
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot()
    s2.resume_match()
    view = s2._station_view("u1")
    assert view["item_available"] is False, f"the taken item reads as taken straight after the resume: {view}"
    assert view["next_spawn_at_ms"] == go + 120_000, view


def test_the_snapshot_written_at_the_resume_keeps_the_powerup_schedule():
    """Opus review of the CI fix: resume_match persists at once, and the snapshot took `powerups` only from the ADOPTED
    schedule. Adopting it lazily meant that snapshot had none, so a second crash before the first tick lost the taken
    item for good."""
    import json
    import pathlib
    import tempfile
    s, clock = powerup_session()
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()
    powerup_pickup(s, clock, 5)
    clock.t = go + 70_000
    s._persist_last = 0.0
    s._persist()
    # the ADOPTED branch of resume_match: a match this MC did not start, past its clock, stays in play for the operator
    snap = json.loads(s._persist_path.read_text(encoding="utf-8"))
    snap["match"]["adopted"] = True
    s._persist_path.write_text(json.dumps(snap), encoding="utf-8")
    clock.t = go + int(s.config["time_limit_s"]) * 1000 + 10_000
    s2 = Session(Compiler(), FakeNet(), FakeArmory(demo_armory()), now_ms=clock, voice_rng=random.Random(7))
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot()
    s2.resume_match()                       # it persists before any tick
    assert s2.in_play(), "control: the adopted branch keeps the match in play"
    assert s2._station_view("u1").get("item_available") is not None, "the console shows the item at once"
    snap = json.loads(s._persist_path.read_text(encoding="utf-8"))
    st = (snap.get("powerups") or {}).get("st") or {}
    assert "u1" in st, f"the snapshot written at the resume keeps the schedule: {snap.get('powerups')}"


def test_the_ledger_follows_a_clock_and_a_push_replaced_on_a_live_session():
    """Candidate 2 slice 1: the ledger holds its collaborators, but tests and callers replace `now_ms` and
    `net.push` on a live Session; the ledger must follow them, as the old Session forwarders did."""
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    powerup_live(s, clock)
    before = s.powerup_ledger.station_state("u1")[0]
    assert before is not None
    s.now_ms = lambda: 0                              # a clock far before go-live
    after = s.powerup_ledger.station_state("u1")[0]
    assert after is not None and after["next_spawn_in_ms"] > before["next_spawn_in_ms"], (before, after)
    sent: list = []
    s.net.push = lambda nid, kind, body: sent.append((nid, kind)) or True
    s.powerup_ledger.push_station_update("u1")
    assert ("u1", "station_update") in sent
    p0 = next(iter(s.players.values()))
    assert s.powerup_ledger._player(p0["player_id"]) is p0 and s.powerup_ledger._player_num(p0["player_num"]) is p0
    s.players = {}                                    # a restore replaces the roster dict
    assert s.powerup_ledger._player(p0["player_id"]) is None and s.powerup_ledger._player_num(p0["player_num"]) is None


# --------------------------------------------------------------------------- the AMMO item (Tony, field 2026-10-17)
def test_the_ammo_preset_is_a_refill_item_with_its_own_schedule():
    item = PU.expand("ammo", WeaponCatalog())
    assert item == {"kind": "ammo", "name": "AMMO", "color": "#9be22d", "refill": "spawn",
                    "spawn_every_s": PU.AMMO_SPAWN_EVERY_S, "first_at_s": PU.AMMO_SPAWN_EVERY_S}
    assert PU.AMMO_SPAWN_EVERY_S == 60
    assert PU.invalid_reason(item) is None
    assert PU.preset_of(item) == "ammo"
    # CONTROL: the other presets still map to themselves
    assert PU.preset_of(PU.expand("overshield", WeaponCatalog())) == "overshield"


def test_the_ammo_colour_is_clear_of_the_team_colours_and_the_other_presets():
    from brx_mcp.mc.types import TEAM_COLOUR_HEX

    def rgb(h):
        return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

    def dist(a, b):
        return sum((x - y) ** 2 for x, y in zip(rgb(a), rgb(b))) ** 0.5
    ammo = PU.expand("ammo", WeaponCatalog())["color"]
    others = [*TEAM_COLOUR_HEX, *(PU.expand(p, WeaponCatalog())["color"] for p in PU.PRESET_IDS if p != "ammo")]
    for c in others:
        assert dist(ammo, c) > 80, (ammo, c, dist(ammo, c))


def test_invalid_reason_checks_an_ammo_item():
    good = PU.expand("ammo", WeaponCatalog())
    assert PU.invalid_reason({**good, "refill": "reserve"}) is not None, "MC ships only spawn"
    assert PU.invalid_reason({k: v for k, v in good.items() if k != "refill"}) is not None
    assert PU.invalid_reason({**good, "spawn_every_s": 0}) is not None
    assert PU.invalid_reason({**good, "kind": "bogus"}) is not None


def test_an_ammo_item_refuses_charges_and_amount_and_takes_a_respawn_override():
    s, _ = powerup_session()
    s.net.simulate_utility_hello("u1")
    base = {"kind": "powerup", "team": "any", "id": 5, "item_preset": "ammo"}
    _refused(lambda: s.set_station("u1", {**base, "charges": 2}), "CHARGES", "WEAPON")
    _refused(lambda: s.set_station("u1", {**base, "amount": 50}), "AMOUNT", "OVERSHIELD")
    assert s.stations.get("u1", {}).get("assigned") is None
    v = s.set_station("u1", {**base, "spawn_every_s": 90})
    it = v["assigned"]["item"]
    assert it["kind"] == "ammo" and it["spawn_every_s"] == 90 and it["first_at_s"] == 90 and it["refill"] == "spawn"
    assert "charges" not in it and "amount" not in it


def test_an_ammo_station_arms_no_slot_and_adds_nothing_to_the_head():
    s, _ = powerup_session()
    powerup_station(s, "u1", 5, "ammo")
    s.push_config(force=True)
    assert "powerups" not in s._wire_config()
    assert not any(f.startswith("$WEAP,2,") for b in s.bundles.values() for f in b["head"])
    assert PU.weapon_slots([PU.expand("ammo", WeaponCatalog())]) == []


def test_an_ammo_pickup_fact_is_stored_takes_the_item_and_is_never_scored():
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "ammo")
    logged = []
    real_log = s._log
    s._log = lambda nid, kind, body, t, seq=None, parked=False: (logged.append((kind, body)),
                                                                 real_log(nid, kind, body, t, seq, parked))
    go = powerup_live(s, clock)
    clock.t = go + 61_000; s.tick()   # the first spawn is at go + 60 s
    before = {pid: {k: getattr(st, k, None) for k in type(st).__slots__} for pid, st in scorer_of(s).stats.items()}
    p = s.players[s.node_player["phone-1"]]
    ev = {"type": "pickup", "t": clock.t, "match_id": head_of(s)["match_id"], "node_id": "phone-1",
          "player_id": p["player_id"], "station_id": 5, "item_kind": "ammo", "refilled": {"0": 12, "1": 3}, "seq": 3}
    assert E.validate_event(dict(ev))["item_kind"] == "ammo"
    s.ingest_batch("phone-1", [ev], clock.t)
    assert [k for k, _ in logged] == ["pickup"] and logged[0][1]["refilled"] == {"0": 12, "1": 3}
    assert s._station_view("u1")["item_available"] is False
    assert any(t.endswith(" TOOK AMMO · STATION #5") for t in powerup_feed(s)), powerup_feed(s)
    after = {pid: {k: getattr(st, k, None) for k in type(st).__slots__} for pid, st in scorer_of(s).stats.items()}
    assert after == before


def test_every_preset_default_is_a_legal_override():
    """Codex review of the AMMO item: ITEMS sends a preset's own `spawn_every_s` back as an override, and RESTORE does
    too, so a default off the 30 s override grid (AMMO's first 45 s) made assigning that item a 400."""
    from brx_mcp.mc import powerups as pu
    for preset in pu.PRESET_IDS:
        item = pu.expand(preset)
        out = pu.apply_overrides(item, {"spawn_every_s": item["spawn_every_s"]})
        assert out["spawn_every_s"] == item["spawn_every_s"], preset


def test_an_in_play_re_arm_follows_the_config_with_the_schedule():
    # F658: every station_config makes a powerup forget MC's last station_update, so MC sends the schedule again
    # right after it (config, then update), on UNLOCK as on a hello. Outside the match in play, nothing follows.
    s, clock = powerup_session()
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 25_000; s.tick()
    s.net.pushed.clear()
    s.unlock_stations()
    kinds = [k for n, k, _ in s.net.pushed if n == "u1"]
    assert kinds == ["station_config", "station_update"], kinds
    assert _pushed(s, "station_update", "u1") == [{"id": 5, "available": False, "next_spawn_in_ms": 35_000}]
