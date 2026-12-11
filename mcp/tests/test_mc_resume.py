"""Bench 2026-09-17: MC was restarted during a LIVE match.

The new process came up in MUSTER, both phones stayed LIVE in the old match, and MC could neither
recognise nor end it. A crash, a laptop lid or a restart can do this on the field, so:

* the snapshot carries the running match and a restarted MC RESUMES it (or finishes it, when its end
  passed while MC was down);
* with no snapshot, bound phones reporting a match this MC did not start raise ONE notice, and nothing
  happens until the operator presses RESUME MATCH or END THEIR MATCH.

A34's safety rule is unchanged: MC never ends a match it cannot account for on its own.
"""
from _session import scorer_of
from _session import head_of
import json
import pathlib
import sqlite3
import tempfile


from brx_mcp.mc.fakes import FakeArmory, FakeCompiler, FakeNet, demo_armory
from brx_mcp.mc.state import Session
from brx_mcp.mc.store import Store
from brx_mcp.mc.types import STALE_AFTER_MS, STALE_LIVE_RETELL_MS
from _session import (
    fresh_mc_with_phones_in, go_live_stored, kill, mk_stored_session, online, persisting_live,
    restart_no_repersist, restart_session, resume_status)


def _kills(s, pid):
    return next(r["kills"] for r in scorer_of(s).rows() if r["player_id"] == pid)


def _session_hello(net, node_id, gun_name):
    """A Session refusal must reach Session, rather than stop at the A8 gate."""
    rejected = list(net.rejected)
    node = net.simulate_hello(node_id, gun_name)
    assert net.rejected == rejected, (node_id, net.rejected[len(rejected):])
    return node


def _death(net, clock, ps, killer_i, victim_i, mid, seq):
    clock["t"] += 1000
    net.simulate_event(f"node{victim_i}", {"type": "death", "t": clock["t"], "match_id": mid,
                                           "player_id": ps[victim_i]["player_id"],
                                           "shooter_num": ps[killer_i]["player_num"], "shooter_team": 1},
                       clock["t"], seq=seq)


# ── 1. restart mid-LIVE resumes ────────────────────────────────────────────────────────────────────
def test_a_restart_mid_live_resumes_the_match_and_the_whistle_recaps_facts_from_both_sides():
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    assert _kills(s, ps[0]["player_id"]) == 1, "control: the old process scored the first kill"
    clock["t"] += 20_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    snap = s2.snapshot()
    assert snap["phase"] == "live" and snap["live"]["match_id"] == info["match_id"]
    assert _kills(s2, ps[0]["player_id"]) == 1, "the scorer is rebuilt from the facts sent before the restart"
    for i, p in enumerate(ps):
        tail = demo_armory()[i]["ble"]["tail"]
        node = net2.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-{tail}")
        assert node is not None and node["player"]["player_id"] == p["player_id"]
        assert "config" not in node and "frames" not in node, "a resume never pushes a config to a phone in play"
        assert node["start"]["match_id"] == info["match_id"] and node["start"]["seq"] == info["seq"], \
            "the re-hello start is the SAME start, which the phone takes as a no-op"
        resume_status(net2, clock, i, "live", info["match_id"])
    assert not net2.pushes("control"), "heartbeats for the resumed match are the current match"
    assert "orphan_match" not in s2.snapshot()
    kill(s2, net2, clock, ps, 0, 1, info, seq=2)
    assert _kills(s2, ps[0]["player_id"]) == 2, "a fact after the restart scores"
    s2.control("end")
    assert s2.phase == "recap"
    row = next(r for r in s2.last_recap["rows"] if r["player_id"] == ps[0]["player_id"])
    assert row["kills"] == 2, "the recap holds the facts from before AND after the restart"
    assert len(s2._match_facts(info["match_id"])) == 2, "the old store's facts were carried into the new one"
    ends = [b for _n, _k, b in net2.pushes("control")]
    assert ends and all(b == {"cmd": "end", "match_id": info["match_id"]} for b in ends)


def test_f703_a_player_added_after_a_restart_in_play_hot_joins_with_frames_on_the_match_pin():
    """F703 (chaos `late-join-after-restart`): a resumed MC held no push, so a player added after the restart got the
    match's `start` in the welcome and no frames, and the phone went live with no head. The phones in play still get no
    config (the test above); the new player is compiled on the match's config and its pinned hit plan."""
    from brx_mcp.hitaudio import Plan
    s, net, clock, ps, info = persisting_live()
    pin = Plan(cells={"smg": ("5", "0")}, groups={("5", "0"): ("smg", 3)}, shared=["shotgun"], emp=True)
    s._pinned_hit_plan = pin
    clock["t"] += 5_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert s2._pinned_hit_plan == pin, "the resumed match keeps the plan its guns were armed from"
    restored = s2._pinned_hit_plan
    tail = demo_armory()[0]["ble"]["tail"]
    held = net2.simulate_hello("node0", f"GUN-A-{tail}")
    assert "frames" not in held, "control: a phone in play keeps its head"
    late = s2.add_player("LATE", gun_id="GUN-C")
    node = net2.simulate_hello("node2", f"GUN-C-{demo_armory()[2]['ble']['tail']}")
    assert node is not None and node["player"]["player_id"] == late["player_id"]
    pushed = {k: b for n, k, b in net2.pushed if n == "node2" and k in ("config", "start")}    # F704: the push, not the welcome
    assert pushed["config"]["frames"] == s2.bundles[late["player_id"]], pushed
    assert pushed["config"]["config"]["config_id"] == s.config["config_id"]
    assert pushed["start"]["match_id"] == info["match_id"]
    assert s2._pinned_hit_plan is restored, "the joiner compiled on the restored pin, not a re-derived plan"
    # a player in play who swaps to a spare phone after the restart: MC holds their frames, the new phone does not
    swap = net2.simulate_hello("spare-1", f"GUN-B-{demo_armory()[1]['ble']['tail']}")
    assert swap is not None and swap["player"]["player_id"] == ps[1]["player_id"]
    assert swap["frames"] == s2.bundles[ps[1]["player_id"]] and "start" in swap, swap
    s2._persist_last = 0.0
    s2._persist()
    s3, net3 = restart_no_repersist(s2, clock)
    assert s3.resume_match() == "live" and s3._pinned_hit_plan == pin, "a second restart keeps the push and the pin"
    # the joiner never acked its head (its welcome was lost): bound before this restart is not holding the head
    again = net3.simulate_hello("node2", f"GUN-C-{demo_armory()[2]['ble']['tail']}")
    assert again["frames"] == s3.bundles[late["player_id"]], "a node bound but never acked gets its frames again"
    held = net3.simulate_hello("node0", f"GUN-A-{tail}")
    assert "frames" not in held, "control: a phone in play that acked its head keeps it"
    s3._bind("node0", s3.players[late["player_id"]])         # the phone plays someone else for a while...
    back = net3.simulate_hello("node0", f"GUN-A-{tail}")    # ...and returns to its own player
    assert back["frames"] == s3.bundles[ps[0]["player_id"]], "the ack it gave before no longer proves what its gun holds"
    assert Plan.from_json({"cells": {"x": ["1"]}, "groups": []}) is None and Plan.from_json(None) is None
    # a saved pin MC cannot read keeps the resume closed: a joiner on a re-derived plan could mis-key every hit
    s3._persist_last = 0.0
    s3._persist()
    saved = json.loads(s3._persist_path.read_text())
    saved["match"]["hit_plan"] = {"cells": {"smg": ["5"]}, "groups": []}
    s3._persist_path.write_text(json.dumps(saved))
    s4, _net4 = restart_no_repersist(s3, clock)
    assert s4.resume_match() == "live" and not s4.match.resumed_push and s4._pinned_hit_plan is None


def test_a_released_live_station_recap_survives_an_mc_restart():
    """F184 polish: RELEASE removes the only live row, so its frozen tally belongs in the snapshot."""
    s, net, clock, ps = mk_stored_session(2, "tdm", {"respawn": {"type": "scanner", "delay_s": 15}})
    net.simulate_utility_hello("brxu-live")
    s.set_station("brxu-live", {"kind": "respawn", "team": "blue", "id": 3})
    for i, p in enumerate(ps):
        online(s, net, clock, p, i)
    s.push_config()
    for i in range(2):
        net.simulate_node_message(f"node{i}", "ack_config", {"config_id": s.config["config_id"], "ok": True,
                                                               "gun_echo": "$LCD"}, clock["t"])
    info = s.start(runway_s=3)
    clock["t"] = info["go_live_t"] + 1
    s.tick()
    net.simulate_status("brxu-live", {"node_id": "brxu-live", "arm_state": "connected", "synced": False,
                                        "role": "utility", "kind": "respawn", "station_id": 3, "armed": True,
                                        "revives": 4}, clock["t"])
    assert s.release_station("brxu-live")
    net.simulate_status("brxu-live", {"node_id": "brxu-live", "arm_state": "connected", "synced": False,
                                        "role": "utility", "kind": "respawn", "station_id": 3, "armed": True,
                                        "revives": 5}, clock["t"])
    net.simulate_status("brxu-live", {"node_id": "brxu-live", "arm_state": "connected", "synced": False,
                                        "role": "utility", "kind": "respawn", "station_id": 3, "armed": True,
                                        "revives": "six"}, clock["t"])

    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    s2, _net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"
    s2.control("end")

    # F401: a restart does not carry `self.nodes` forward, so the released station's node has no
    # `last_seen_ms` here -- unsynced, same as any other node MC has not heard from yet this process.
    assert s2.last_recap["stations"] == [{"node_id": "brxu-live", "kind": "respawn", "id": 3,
                                            "team": 1, "heard": True, "revives": 5, "synced": False}]


def test_the_snapshot_keeps_the_finished_match_for_recap():
    s, net, clock, ps, info = persisting_live()
    s._persist_last = 0.0
    s._persist()
    s.control("end")
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "recap" and s2.phase == "recap"
    assert s2.recap()["sync"]["pending"]


# ── 2. restart after the end time finishes the match ───────────────────────────────────────────────
def test_a_restart_after_the_end_time_restores_it_finished_and_ends_a_phone_still_live():
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s._persist_last = 0.0
    s._persist()
    clock["t"] = info["go_live_t"] + 600_000 + 6_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "recap"
    assert s2.last_recap is not None
    assert next(r for r in s2.last_recap["rows"] if r["player_id"] == ps[0]["player_id"])["kills"] == 1
    assert [m["match_id"] for m in s2.store.matches()] == [info["match_id"]], "the archive row is written"
    tail = demo_armory()[1]["ble"]["tail"]
    net2.simulate_hello("node1", f"GUN-B-{tail}")
    resume_status(net2, clock, 1, "live", info["match_id"])
    assert {"cmd": "end", "match_id": info["match_id"]} in [b for n, _k, b in net2.pushes("control") if n == "node1"], \
        "A34: a phone still live in the finished match is told to end"
    assert "orphan_match" not in s2.snapshot()


def test_a_restart_in_recap_still_ends_a_phone_that_missed_the_end():
    s, net, clock, ps, info = persisting_live()
    s.control("end")
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "recap"
    tail = demo_armory()[1]["ble"]["tail"]
    net2.simulate_hello("node1", f"GUN-B-{tail}")
    resume_status(net2, clock, 1, "live", info["match_id"])
    assert [b for n, _k, b in net2.pushes("control") if n == "node1"] == [{"cmd": "end", "match_id": info["match_id"]}]


# ── 2b. F-2026-09-17d: a FAR TOO OLD snapshot is restored finished, never resumed ───────────────────
def test_a_snapshot_far_too_old_is_restored_finished_not_resumed():
    """The bound is 2x the time limit -- BELOW where the ordinary "past the time limit" check would
    itself have caught it, so this isolates the age cap and not the existing time-limit check. A crash
    the operator only found later must not boot straight back into a LIVE match nobody is still playing."""
    s, net, clock, ps, info = persisting_live(cfg={"time_limit_s": 3})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s._persist_last = 0.0
    s._persist()                                    # `saved_ms` == now: the last write before the crash
    clock["t"] += 2 * 3_000 + 500                    # past the 2x-time-limit AGE bound (6 s)...
    assert clock["t"] < info["go_live_t"] + 3_000 + 5_000, \
        "keep this inside the ordinary time-limit-passed window so only the age cap can be firing"
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "recap"
    assert s2.phase == "recap"
    row = next(r for r in s2.last_recap["rows"] if r["player_id"] == ps[0]["player_id"])
    assert row["kills"] == 1, "the kill logged before the crash still scores"


def test_an_untimed_snapshot_over_an_hour_old_is_restored_finished_not_resumed():
    """An untimed config has no clock of its own to catch a stale snapshot, so the bound is a flat hour."""
    s, net, clock, ps, info = persisting_live(cfg={"time_limit_s": 30})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s.config["time_limit_s"] = None       # the STORED match's config is untimed (no clock of its own);
    s._persist_last = 0.0                 # set directly -- `set_config` would refuse it on this path today
    s._persist()
    clock["t"] += 3_600_000 + 1
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "recap"
    assert s2.phase == "recap"


def test_a_snapshot_inside_the_bound_still_resumes_live():
    """The age cap must not fire on an ordinary quick restart."""
    s, net, clock, ps, info = persisting_live(cfg={"time_limit_s": 30})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s._persist_last = 0.0
    s._persist()
    clock["t"] += 5_000                              # well inside the 2x-time-limit bound
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"
    assert s2.phase == "live"


# ── 2c. F-2026-09-17e: the resume import never writes to the OLD process's store ────────────────────
def test_the_old_store_is_opened_read_only_for_the_resume_import():
    """A resume only ever READS another process's store (`state._import_facts`)."""
    path = pathlib.Path(tempfile.mkdtemp()) / "old.sqlite"
    w = Store("old", path)
    w.log("node0", "status", 1, 0, 0, "m1", False, {"hp": 1})
    w.close()
    assert not pathlib.Path(str(path) + "-wal").exists(), "a clean close checkpoints the WAL away"

    ro = Store("resume", path, read_only=True)
    try:
        assert len(ro.events(match_id="m1")) == 1, "a read-only store still reads"
        try:
            ro.log("node0", "status", 2, 0, 0, "m1", False, {})
            raise AssertionError("a read-only store accepted a write")
        except sqlite3.OperationalError:
            pass
        assert len(ro.events(match_id="m1")) == 1, "the rejected write left no trace"
    finally:
        ro.close()


def test_resume_still_reads_the_old_store_now_that_it_is_opened_read_only():
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    clock["t"] += 20_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == 1, "the facts were still read back through the read-only open"


def test_a_failed_facts_import_raises_a_loud_distinct_alert_not_just_a_log_line():
    """Polish review: `_import_facts`'s failure used to be log-only, and `resume_match` goes straight
    on to say RESUMED THE MATCH IN PLAY right after it — which reads as an ordinary resume even though
    the scorer has nothing from before the restart. The operator needs a loud, separate feed line."""
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    clock["t"] += 20_000
    s._persist_last = 0.0
    s._persist()
    old_path = pathlib.Path(s.store.path)
    s.store.close()
    old_path.write_bytes(b"not a sqlite file")   # the old process's store cannot be read back
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"
    assert any(f.get("kind") == "alert" and "COULD NOT READ THE OLD SESSION" in f.get("text", "")
               for f in s2.feed), s2.feed
    assert _kills(s2, ps[0]["player_id"]) == 0, "with the old facts unreadable, the scorer really starts from zero"


def test_restore_snapshot_clears_a_half_set_resume_pending_when_a_later_step_fails():
    """Polish review: `self._resume_pending` is assigned from `snap['match']` partway through
    `restore_snapshot`, before the loadout/config repairs that run after it. A snapshot that fails one
    of THOSE later steps must not leave a half-restored match dict sitting in `_resume_pending` for the
    very next `resume_match()` call to pick up — 'restore failed — starting clean' has to mean the
    whole restore, not just the player roster."""
    s, net, clock, ps, info = persisting_live()
    s._persist_last = 0.0
    s._persist()
    snap = json.loads(s._persist_path.read_text())
    assert snap.get("match"), "setup: a live match is in the snapshot"
    del snap["config"]["mode"]   # breaks the loadout-policy repair, which runs AFTER _resume_pending is set
    s._persist_path.write_text(json.dumps(snap))
    net2 = FakeNet()
    store2 = Store("t2", pathlib.Path(tempfile.mkdtemp()) / "s2.sqlite")
    s2 = Session(FakeCompiler(), net2, FakeArmory(demo_armory()), store=store2, now_ms=lambda: clock["t"])
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot() == 0, "setup: the corrupt config must fail the whole restore"
    assert s2._resume_pending is None, \
        "a failed restore must not leave a half-restored match pending for the next resume_match()"
    assert s2.resume_match() is None


# ── 2d. F-2026-09-17e: a resume into ARMED re-queues the VIP role for go-live ───────────────────────
def test_a_resume_into_armed_still_queues_the_vip_role_for_go_live():
    """`_schedule()` queues the VIP announcement itself (`_queue_roles_for_live`); a resume that lands
    back in ARMED -- a restart that beat the countdown -- must queue it too, or the VIP never hears it."""
    s, net, clock, ps = mk_stored_session(2, "ffa")
    for i, p in enumerate(ps):
        online(s, net, clock, p, i)
    s.set_config({"vip_player_id": ps[1]["player_id"]})
    s.push_config(force=True)
    for i in range(2):
        net.simulate_node_message(f"node{i}", "ack_config", {"config_id": s.config["config_id"], "ok": True,
                                                              "gun_echo": "$LCD"}, clock["t"])
    info = s.start(runway_s=30, force=True)
    assert s.phase == "armed"
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "armed"
    tail = demo_armory()[1]["ble"]["tail"]
    net2.simulate_hello("node1", f"GUN-B-{tail}")           # the VIP's phone re-binds after the restart
    clock["t"] = info["go_live_t"] + Session.ROLE_SETTLE_MS
    s2.tick()
    alerts = [(nid, b) for nid, k, b in net2.pushed if k == "alert" and b.get("kind") == "role"]
    assert len(alerts) == 1, "the resumed match must still hand the VIP their role at go-live"
    nid, body = alerts[0]
    assert nid == "node1" and body["player_id"] == ps[1]["player_id"]
    assert body["role"] == {"name": "vip", "on": True}


def test_phones_in_a_match_this_mc_did_not_start_raise_the_notice_and_nothing_happens():
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    orphan = s.snapshot()["orphan_match"]
    assert orphan == {"match_id": "m-old", "phones": 2, "players": ["OP0", "OP1"], "arm_state": "live",
                      "can_resume": True}
    for _ in range(5):
        clock["t"] += 1000
        for i in range(2):
            resume_status(net, clock, i, "live", "m-old")
        s.tick()
    assert net.pushed[before:] == [], "no control, no config and no start without the operator"
    assert s.phase == "kit" and scorer_of(s) is None and head_of(s) is None


def test_the_notice_goes_away_when_the_phones_stop_reporting_that_match():
    s, net, clock, ps, _ = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    for i in range(2):
        resume_status(net, clock, i, "kitted", "m-old")
    assert "orphan_match" not in s.snapshot()
    resume_status(net, clock, 0, "live", "m-old")
    assert s.snapshot()["orphan_match"]["phones"] == 1
    clock["t"] += 9_000                                    # silent past STALE_AFTER_MS: no claim any more
    assert "orphan_match" not in s.snapshot()


def test_an_unbound_phone_in_an_unknown_match_raises_the_notice_too():
    """F261, bench 2026-09-18: a phone MC has never bound to a player still gets to claim an orphan
    match. Before the fix this stranger raised nothing, the same gap that hid the exact case the
    feature exists for -- a freshly restarted MC with no roster typed in yet (below)."""
    s, net, clock, ps = mk_stored_session(1, "ffa")
    net.simulate_hello("stranger", "GUN-Z-0000")
    net.simulate_status("stranger", {"arm_state": "live", "match_id": "m-old"}, clock["t"])
    assert "stranger" not in s.node_player, "setup: the hello never matched a player"
    orphan = s.snapshot()["orphan_match"]
    assert orphan == {"match_id": "m-old", "phones": 1, "players": ["stranger"], "arm_state": "live",
                      "can_resume": True}


def test_f261_a_freshly_restarted_mc_with_no_roster_yet_still_sees_the_orphan():
    """F261, bench 2026-09-18 bench finding: MC restarted with its session file moved aside comes up
    with NO roster and NO node bindings at all -- the field case of MC coming up on a different
    laptop. The phones carry on LIVE regardless, and their heartbeats must be enough on their own:
    `orphan_match` must not stay absent just because nothing is bound yet."""
    s, net, clock, ps = mk_stored_session(0, "ffa")
    for i in range(2):
        net.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-0000")
        resume_status(net, clock, i, "live", "m-old")
    assert not s.node_player, "setup: a fresh MC has bound nobody"
    orphan = s.snapshot()["orphan_match"]
    assert orphan["match_id"] == "m-old" and orphan["phones"] == 2
    assert sorted(orphan["players"]) == ["node0", "node1"], "no display name yet, so the node id stands in"
    assert orphan["can_resume"] is True


def test_no_notice_in_a_normal_muster_kit_lobby_live_and_recap():
    s, net, clock, ps = mk_stored_session(2, "ffa")
    assert "orphan_match" not in s.snapshot() and s.phase == "kit"
    s2, net2, clock2, ps2, info = go_live_stored(2, "ffa")
    for i in range(2):
        resume_status(net2, clock2, i, "live", info["match_id"])
    assert "orphan_match" not in s2.snapshot()
    s2.control("end")
    for i in range(2):
        resume_status(net2, clock2, i, "kitted", info["match_id"])
    assert s2.phase == "recap" and "orphan_match" not in s2.snapshot()
    # a phone still armed for a start MC itself replaced (a reschedule mints a new match id)
    s3, net3, clock3, ps3 = mk_stored_session(2, "ffa")
    for i, p in enumerate(ps3):
        online(s3, net3, clock3, p, i)
    s3.push_config(force=True)
    first = s3.start(runway_s=30, force=True)
    s3.reschedule(20)
    resume_status(net3, clock3, 0, "armed", first["match_id"])
    assert s3.phase == "armed" and "orphan_match" not in s3.snapshot()


# ── 4. RESUME MATCH adopts ─────────────────────────────────────────────────────────────────────────
def test_resume_match_adopts_the_phones_match_and_scores_from_the_facts_mc_holds():
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    _death(net, clock, ps, 0, 1, "m-old", seq=7)          # logged, parked: MC runs no match yet
    assert scorer_of(s) is None
    s.adopt_orphan("m-old")
    assert s.phase == "live" and head_of(s)["match_id"] == "m-old"
    assert _kills(s, ps[0]["player_id"]) == 1, "the fact that arrived before RESUME scores"
    assert not [k for _n, k, _b in net.pushed[before:] if k in ("config", "start", "control")], \
        "adopting pushes nothing to a phone in play"
    for i in range(2):
        resume_status(net, clock, i, "live", "m-old")
    assert not net.pushes("control") and "orphan_match" not in s.snapshot()
    tail = demo_armory()[0]["ble"]["tail"]
    node = net.simulate_hello("node0", f"GUN-A-{tail}")
    assert node is not None and "start" not in node and "config" not in node, \
        "an adopted match has no start of MC's own to hand a phone"
    _death(net, clock, ps, 0, 1, "m-old", seq=8)
    assert _kills(s, ps[0]["player_id"]) == 2
    s.control("end")
    assert s.phase == "recap"
    assert {"cmd": "end", "match_id": "m-old"} in [b for _n, _k, b in net.pushes("control")]


# ── F-2026-09-17c: an adopted match arms no end of MC's own ────────────────────────────────────────
# MC holds no config for a match it did not start — `self.config` is the operator's CURRENT DRAFT, which
# need not match what the phones are actually playing to. A short draft used to end their match early.

def test_an_adopted_match_never_ends_early_on_mcs_current_draft_time_limit():
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.set_config({"time_limit_s": 5})              # the draft's clock, not the real match's
    s.adopt_orphan("m-old")
    assert s.phase == "live"
    clock["t"] += 60_000                           # well past the draft's 5 s + grace
    s.tick()
    assert s.phase == "live" and head_of(s) is not None, \
        "MC must not end an adopted match on its own draft's clock"
    s.control("end")                               # the operator can still stop it by hand
    assert s.phase == "recap"


def test_an_adopted_match_never_ends_early_on_mcs_current_draft_frag_limit():
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.set_config({"scoring": {"frag_limit": 1}})   # the draft's cap, not the real match's
    s.adopt_orphan("m-old")
    assert s.phase == "live"
    _death(net, clock, ps, 0, 1, "m-old", seq=1)   # one kill reaches the DRAFT's cap of 1
    assert s.phase == "live" and head_of(s) is not None, \
        "MC must not end an adopted match on its own draft's frag limit"
    assert not net.pushes("control"), "no control{end} went out on the draft's cap"
    s.control("end")
    assert s.phase == "recap"


def test_an_adopted_match_past_the_draft_frag_limit_still_confirms_later_kills():
    """F357 polish r1: the draft's cap sets `limit_reached_t` in an adopted match but ends nothing, so it is not a
    whistle. Kills after it are still confirmed."""
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.set_config({"scoring": {"frag_limit": 1}})
    s.adopt_orphan("m-old")
    _death(net, clock, ps, 0, 1, "m-old", seq=1)   # reaches the DRAFT's cap of 1: the match plays on
    assert s.phase == "live" and scorer_of(s).limit_reached_t is not None, "control: the draft cap was reached"
    cues = lambda: [b for n, k, b in net.pushed if k == "feedback" and b.get("kind") == "kill" and n == "node1"]
    n0 = len(cues())
    _death(net, clock, ps, 1, 0, "m-old", seq=1)
    assert len(cues()) == n0 + 1, "a kill after a draft cap that ended nothing lost its confirm"


def test_adopting_notes_but_does_not_end_a_draft_cap_the_replayed_facts_already_reach():
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    _death(net, clock, ps, 0, 1, "m-old", seq=1)   # logged before MC adopts the match
    s.set_config({"scoring": {"frag_limit": 1}})   # the draft's cap the replay already reaches
    s.adopt_orphan("m-old")
    assert s.phase == "live" and head_of(s) is not None, \
        "reaching the draft's cap in the replay must record, never end, an adopted match"
    assert any("DOES NOT END AN ADOPTED MATCH" in (e.get("text") or "") for e in s.feed)


def test_adopting_notes_a_draft_hold_target_the_replayed_facts_already_reach_not_frag_limit():
    """Low (brx1 review of e8811fea): the adopt-orphan note named FRAG LIMIT unconditionally, even for
    a koth draft whose own hold target is what the replay actually reached (the same fix as
    `resume_match`'s crossed-limit branch, above)."""
    s, net, clock, ps, before = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    clock["t"] += 1000
    net.simulate_event("node0", {"type": "possession", "match_id": "m-old", "node_id": "node0",
                                 "player_id": ps[0]["player_id"], "t": clock["t"], "site": "A",
                                 "hold_ms": {"1": 30_000}, "observed_ms": 30_000}, clock["t"], seq=1)
    s.set_config({"mode": "koth", "scoring": {"hold_target_s": 30}})   # the draft's target the replay already reaches
    s.adopt_orphan("m-old")
    assert s.phase == "live" and head_of(s) is not None, \
        "reaching the draft's target in the replay must record, never end, an adopted match"
    assert any("DOES NOT END AN ADOPTED MATCH" in (e.get("text") or "") for e in s.feed)
    assert any("HOLD TARGET" in (e.get("text") or "") and "FRAG LIMIT" not in (e.get("text") or "") for e in s.feed), s.feed


def test_resume_is_refused_while_mc_runs_its_own_match():
    s, net, clock, ps, info = go_live_stored(2, "ffa")
    resume_status(net, clock, 1, "live", "m-other")
    assert s.snapshot()["orphan_match"]["can_resume"] is False
    try:
        s.adopt_orphan("m-other")
        raise AssertionError("adopted over a running match")
    except ValueError:
        pass
    assert head_of(s)["match_id"] == info["match_id"]


# ── 5. END THEIR MATCH reaches those phones only ───────────────────────────────────────────────────
def test_end_their_match_tells_only_the_phones_in_that_match():
    s, net, clock, ps, before = fresh_mc_with_phones_in(3, ["m-old", "m-old", "m-else"])
    assert s.snapshot()["orphan_match"]["match_id"] == "m-old", "the match most phones report leads"
    s.end_orphan("m-old")
    ends = [(n, b) for n, k, b in net.pushed[before:] if k == "control"]
    assert sorted(ends, key=lambda e: e[0]) == [("node0", {"cmd": "end", "match_id": "m-old"}),
                                                ("node1", {"cmd": "end", "match_id": "m-old"})]
    assert s.snapshot()["orphan_match"]["match_id"] == "m-else", "the other match is still the operator's call"
    assert s.phase == "kit" and scorer_of(s) is None
    clock["t"] += STALE_LIVE_RETELL_MS + 1000
    resume_status(net, clock, 0, "live", "m-old")
    assert len([1 for n, k, b in net.pushed if n == "node0" and k == "control"]) == 2, \
        "a phone that missed the end is told again, as for a match MC retired itself"
    assert not [1 for n, k, b in net.pushed if n == "node2" and k == "control"]


# ── A47 review: an ADOPTED match survives a restart unfinished ─────────────────────────────────────
def test_a_restart_never_finishes_an_adopted_match_on_the_draft_clock():
    """MC holds no config for an adopted match, so the draft's clock and the age bound are guesses. A
    finish here armed the end delivery at phones still playing it."""
    s, net, clock, ps, _ = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.set_config({"time_limit_s": 5})
    s.adopt_orphan("m-old")
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    assert s.snapshot()["phase"] == "live"
    clock["t"] += 60_000                                   # past the draft's clock AND the 2x age bound
    s2, net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live", "an adopted match is never finished by a restart"
    assert s2.last_recap is None and not s2._end_delivery, "no recap, and no end delivery at the phones"
    tags = [(e["tag"], e["text"]) for e in s2.feed]
    assert any(tag == "NOTE" and "PRESS END" in text for tag, text in tags), tags
    assert any(tag == "RESUMED" for tag, _text in tags), tags
    assert not net2.pushes("control")


def test_an_untimed_old_snapshot_resumes_when_a_phone_still_plays_the_match():
    s, net, clock, ps, info = persisting_live(cfg={"time_limit_s": 30})
    s.config["time_limit_s"] = None
    s._persist_last = 0.0
    s._persist()
    clock["t"] += 3_600_000 + 1
    s2, net2 = restart_no_repersist(s, clock)
    tail = demo_armory()[0]["ble"]["tail"]
    net2.simulate_hello("node0", f"GUN-A-{tail}")
    resume_status(net2, clock, 0, "live", info["match_id"])      # a fresh heartbeat still names the match
    assert s2.resume_match() == "live"
    assert not s2._end_delivery and s2.last_recap is None
    assert s2.feed[0]["tag"] == "NOTE" and "STILL PLAYS" in s2.feed[0]["text"]


# ── A47 review: an adopted match the phones have ended says so on the MATCH screen ─────────────────
def test_phones_ended_shows_only_when_every_claiming_phone_has_ended_the_adopted_match():
    s, net, clock, ps, _ = fresh_mc_with_phones_in(3, ["m-old", "m-old", "m-old"])
    s.adopt_orphan("m-old")
    assert "phones_ended" not in s.snapshot()["live"]
    resume_status(net, clock, 0, "kitted", "m-old")
    resume_status(net, clock, 1, "kitted", "m-old")
    assert "phones_ended" not in s.snapshot()["live"], "one phone still reports LIVE"
    resume_status(net, clock, 2, "idle", None)                   # a relaunched phone: no claim either way
    assert s.snapshot()["live"]["phones_ended"] is True
    assert s.phase == "live" and not net.pushes("control"), "MC shows it and ends nothing itself"


def test_phones_ended_is_never_set_on_mcs_own_match():
    s, net, clock, ps, info = go_live_stored(2, "ffa")
    for i in range(2):
        resume_status(net, clock, i, "kitted", info["match_id"])
    assert "phones_ended" not in s.snapshot()["live"]


def test_pl4_phones_ended_needs_a_heartbeat_from_every_bound_phone_since_mc_started():
    s, net, clock, ps = mk_stored_session(3, "ffa")
    for i, p in enumerate(ps[:2]):
        online(s, net, clock, p, i)
    resume_status(net, clock, 0, "live", "m-old")
    resume_status(net, clock, 1, "live", "m-old")
    s.adopt_orphan("m-old")
    net.simulate_hello("node2", f"GUN-C-{demo_armory()[2]['ble']['tail']}")   # bound, but no heartbeat since this MC started
    assert s.players[ps[2]["player_id"]].get("node_id") == "node2", "setup: bound"
    resume_status(net, clock, 0, "kitted", "m-old")
    resume_status(net, clock, 1, "kitted", "m-old")
    assert "phones_ended" not in s.snapshot()["live"], "a phone not heard yet may still be playing"
    resume_status(net, clock, 2, "kitted", "m-old")
    assert s.snapshot()["live"]["phones_ended"] is True, "control"


def test_pl4_phones_ended_counts_only_fresh_heartbeats():
    s, net, clock, ps, _ = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.adopt_orphan("m-old")
    resume_status(net, clock, 0, "live", "m-other")        # an old claim of another match
    clock["t"] += STALE_AFTER_MS + 1
    resume_status(net, clock, 1, "idle", None)             # the other phone: no claim
    assert "phones_ended" not in s.snapshot()["live"], "a stale claim is not news"
    resume_status(net, clock, 0, "live", "m-other")
    assert s.snapshot()["live"]["phones_ended"] is True, "control: the same claim, fresh"


def test_a_restart_from_a_live_snapshot_keeps_a_late_team_kill_frozen_out():
    """F356 round 3: the cap fired and a late team kill (stamped before the capping kill) was stored, but
    the post-whistle snapshot write was lost (`_persist` swallows a failed write), so the new process reads
    the LIVE snapshot from before the cap. `resume_match` replays the stored facts in `t` order, which
    scored the team kill BEFORE the capping kill: the cap vanished and MC resumed a match the field had
    heard end. The whistle's moment is an arrival fact, so the resume derives it from the stored facts in
    arrival order and freezes the same team kill the live scorer froze.
    """
    s, net, clock, ps, info = go_live_stored(4, "tdm", {"scoring": {"frag_limit": 2, "win_by": "kills"}})
    good = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_path = good
    t0 = clock["t"]
    kill(s, net, clock, ps, 0, 1, info, seq=1)          # team A 1, at t0+1000
    s._persist_last = 0.0
    s._persist()                                        # the last snapshot that reached the disk: LIVE
    s._persist_path = good.parent / "gone" / "session.json"     # every later write fails
    kill(s, net, clock, ps, 2, 3, info, seq=2)          # team A 2: the cap, at t0+2000
    assert s.phase == "recap"
    team_a = scorer_of(s).stats[ps[0]["player_id"]].team_id
    net.simulate_event("node2", {"type": "death", "t": t0 + 1200, "match_id": info["match_id"],
                                 "player_id": ps[2]["player_id"], "shooter_num": ps[0]["player_num"],
                                 "shooter_team": 1}, clock["t"] + 300, seq=10)     # P0 team-kills P2, late
    assert scorer_of(s).team_scores()[team_a] == 2, "control: the live scorer froze the late team kill out"
    s._persist_path = good
    clock["t"] += 5_000
    s2, _net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "recap", "the resumed facts still reach the cap the field heard"
    assert scorer_of(s2).team_scores()[team_a] == 2, f"the restart lowered the board: {scorer_of(s2).team_scores()}"
    assert s2.last_recap["winner"]["team_id"] == team_a


def test_a_resume_ignores_a_cap_only_the_t_order_replay_passes_and_a_real_cap_still_ends_it():
    """F363: the live board (arrival order) never reached the cap, but the `t`-order replay passes it for a
    moment before a team kill takes it back. The resume must keep the match live, and a real cap after it
    must still end the match."""
    s, net, clock, ps, info = go_live_stored(4, "tdm", {"scoring": {"frag_limit": 2, "win_by": "kills"}})
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    t0, mid = clock["t"], info["match_id"]

    def death(killer, victim, t, seq):
        clock["t"] += 100
        net.simulate_event(f"node{victim}", {"type": "death", "t": t, "match_id": mid,
                                             "player_id": ps[victim]["player_id"],
                                             "shooter_num": ps[killer]["player_num"], "shooter_team": 1},
                           clock["t"], seq=seq)
    death(0, 2, t0 + 3000, 1)       # the team kill arrives first, stamped last
    death(0, 1, t0 + 1000, 1)       # team A: -1, then 0, then 1 in arrival order
    death(2, 3, t0 + 2000, 1)       # ...but 1, 2 (the cap), 1 in t order
    team_a = scorer_of(s).stats[ps[0]["player_id"]].team_id
    assert s.phase == "live" and scorer_of(s).team_scores()[team_a] == 1, "control: live never reached the cap"
    clock["t"] += 5_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live", f"the resume ended the match: {s2.phase} {s2.end_reason}"
    for i in range(4):
        tail = demo_armory()[i]["ble"]["tail"]
        net2.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-{tail}")
        resume_status(net2, clock, i, "live", mid)
    clock["t"] += 1000
    net2.simulate_event("node3", {"type": "death", "t": clock["t"], "match_id": mid,
                                  "player_id": ps[3]["player_id"], "shooter_num": ps[0]["player_num"],
                                  "shooter_team": 1}, clock["t"], seq=2)
    assert s2.phase == "recap" and s2.end_reason == "frag_limit", \
        f"a real cap after the resume ends the match: {s2.phase} {scorer_of(s2).team_scores()} {scorer_of(s2).limit_reached_t}"


def test_a_restart_after_a_crossed_hold_target_labels_and_records_it_correctly():
    """Low (brx1 review of e8811fea): three bugs in one path, all frag_limit-only where koth's own
    hold_target_s needed the same treatment.

    1. `_arrival_cap_recv` (F356/F363's own "did the LIVE board really cross this" check) was
       `kills`/`frag_limit` only, so it could never CONFIRM a hold target -- `_build_scorer`'s
       `derive_cap` branch reads "no confirmation" as "the replay passed it only in passing" (F363's
       kills edge case) and wipes the reached limit, which fired on EVERY resume for koth (nothing
       could ever confirm it), so a hold target genuinely reached while MC was down never survived a
       restart at all.
    2. Even once confirmed, the wipe-on-no-confirmation branch discarded only "frag_limit" from
       `_announced`, leaving "hold_target" stuck -- `Scorer._check_hold_target`'s own gate
       (`"hold_target" in self._announced`) would then shut for good.
    3. `resume_match`'s crossed-limit branch unconditionally set `end_reason = "frag_limit"` and said
       "FRAG LIMIT", so even a successfully confirmed+resumed hold target was mislabelled.

    This proves all three: the resume lands in recap, `end_reason` is `"hold_target"`, and the feed
    says HOLD TARGET, never FRAG LIMIT."""
    s, net, clock, ps, info = go_live_stored(2, "koth", {"scoring": {"hold_target_s": 60}})
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist()                         # a snapshot from BEFORE the target was crossed
    frozen = s._persist_path.read_text()   # ...frozen here, as a real crash would leave it: the LIVE
    red = s.config["teams"][0]             # session keeps running and re-persists over the same path
    mid = info["match_id"]                 # the instant the target is crossed, same as any other edit
    clock["t"] += 1000
    net.simulate_event("node0", {"type": "possession", "match_id": mid, "node_id": "node0",
                                 "player_id": ps[0]["player_id"], "t": clock["t"], "site": "A",
                                 "hold_ms": {str(red["tid"]): 60_000}, "observed_ms": 60_000}, clock["t"], seq=1)
    # control: the fact really does cross the target for this (the "old") process
    assert s.phase == "recap" and s.end_reason == "hold_target", (s.phase, s.end_reason)
    s._persist_path.write_text(frozen)   # ...as if that later write never landed; the STORE still has
    s2, net2 = restart_no_repersist(s, clock)   # every fact regardless of what the snapshot says
    assert s2.resume_match() == "recap", s2.phase
    assert s2.end_reason == "hold_target", s2.end_reason
    assert "HOLD TARGET" in s2.feed[0]["text"] and "FRAG LIMIT" not in s2.feed[0]["text"], s2.feed[0]


def test_a_resume_does_not_tell_the_field_the_lead_and_next_kill_wins_again():
    """F362 (k): the resume replay runs with no callbacks, and `_match_state_alerts` skips a fact older
    than FEEDBACK_MAX_AGE_MS, so the replay left `_leader` empty and `next_kill_wins` unannounced. The
    first fresh kill after the resume then told the leader `lead_taken` and the field `next_kill_wins`
    a second time."""
    s, net, clock, ps, info = persisting_live(2, {"scoring": {"frag_limit": 3, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    kill(s, net, clock, ps, 0, 1, info, seq=2)          # P0 on 2: the lead, and cap - 1
    told = [b["kind"] for _, k, b in net.pushed if k == "alert"]
    assert "lead_taken" in told and "next_kill_wins" in told, f"control: the live match told them: {told}"
    clock["t"] += 20_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    for i in range(2):
        tail = demo_armory()[i]["ble"]["tail"]
        net2.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-{tail}")
        resume_status(net2, clock, i, "live", info["match_id"])
    net2.pushed.clear()
    kill(s2, net2, clock, ps, 1, 0, info, seq=3)       # P1 on 1: the lead does not change
    again = [b["kind"] for _, k, b in net2.pushed if k == "alert"]
    assert "lead_taken" not in again and "next_kill_wins" not in again, f"told again after the resume: {again}"


# ── X2: an adopted match keeps the phones' game byte ───────────────────────────────────────────────
# A fresh MC has game_no 1. The phones play under the byte the OLD MC armed (here 42). Before the fix a
# station re-arm after RESUME MATCH moved every station to byte 1: the stations cleared their tally and
# schedule, and the phones dropped the adverts (beacon.js scopes presence by byte).
def _stations_game(net, nid):
    return [b["game"] for n, k, b in net.pushed if n == nid and k == "station_config"]


def test_x2_adopting_takes_the_game_byte_the_phones_report_so_a_station_re_arm_keeps_it():
    s, net, clock, ps = mk_stored_session(2, "ffa")
    for i, p in enumerate(ps):
        online(s, net, clock, p, i)
    net.simulate_utility_hello("util-x2")
    s.set_station("util-x2", {"kind": "respawn", "team": "any", "id": 4})
    for i in range(2):
        resume_status(net, clock, i, "live", "m-old", game_byte=42)
    s.adopt_orphan("m-old")
    assert s._game_byte() == 42, f"the adopted match must run on the phones' byte, not {s._game_byte()}"
    assert s.snapshot()["game_byte"] == 42, "X10: the snapshot names the byte"
    net.pushed.clear()
    s.arm_stations()
    assert _stations_game(net, "util-x2") == [42], "a re-arm must not move the station to another game"


def test_x2_the_game_number_only_moves_forward_when_it_takes_the_phones_byte():
    s, net, clock, ps = mk_stored_session(1, "ffa")
    online(s, net, clock, ps[0], 0)
    s.game_no = 300                                        # byte 45
    resume_status(net, clock, 0, "live", "m-old", game_byte=7)
    s.adopt_orphan("m-old")
    assert s._game_byte() == 7 and s.game_no > 300, s.game_no


def test_x2_an_older_phone_with_no_game_byte_keeps_todays_behaviour():
    s, net, clock, ps, _ = fresh_mc_with_phones_in(2, ["m-old", "m-old"])
    s.adopt_orphan("m-old")
    assert s.game_no == 1 and s._game_byte() == 1


def test_x2_a_malformed_game_byte_is_ignored():
    s, net, clock, ps = mk_stored_session(1, "ffa")
    online(s, net, clock, ps[0], 0)
    resume_status(net, clock, 0, "live", "m-old", game_byte=0)   # 0 = "any game", never a match's byte
    s.adopt_orphan("m-old")
    assert s._game_byte() == 1


# ── F451: a backward wall-clock step must not re-arm a live match ─────────────────────────────────────
def test_f451_a_live_match_resumes_live_after_the_wall_clock_steps_back():
    """Chaos 2026-10-03 (crash-mixed seeds 1-2 under test:all): WSL2 TimeSync stepped MC's clock back just after
    go-live, and the resume compared `now` with `go_live_t` and came back ARMED under live phones."""
    s, net, clock, ps, info = persisting_live()
    assert s.phase == "live"
    clock["t"] = info["go_live_t"] - 3000          # the wall clock steps back 3 s
    s2, _ = restart_session(s, clock)
    assert s2.resume_match() == "live"


def test_f451_the_live_flip_writes_the_snapshot_at_once_so_a_crash_keeps_it():
    s, net, clock, ps = mk_stored_session(2, "ffa")
    for i, p in enumerate(ps):
        online(s, net, clock, p, i)
    s.push_config(force=True)
    for i in range(2):
        net.simulate_node_message(f"node{i}", "ack_config", {"config_id": s.config["config_id"], "ok": True,
                                                              "gun_echo": "$LCD"}, clock["t"])
    info = s.start(runway_s=1, force=True)
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s.persist_now(); s._persist_dirty = True; s.persist_now()   # the ARMED snapshot is on disk
    clock["t"] = info["go_live_t"]
    s.tick()                                        # the LIVE flip, inside the 2 s debounce of that write
    assert s.phase == "live"
    assert json.loads(s._persist_path.read_text())["match"].get("live") is True, "the flip must reach the disk"
    clock["t"] -= 3000                              # then the clock steps back, and MC crashes
    s2, _ = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"


def test_f451_a_snapshot_with_no_live_flag_resumes_as_before():
    """An older snapshot (no `live` key) keeps the clock rule: before go-live it resumes ARMED."""
    s, net, clock, ps, info = persisting_live()
    s._persist_last = 0.0; s._persist()
    snap = json.loads(s._persist_path.read_text()); snap["match"].pop("live", None)
    s._persist_path.write_text(json.dumps(snap))
    clock["t"] = info["go_live_t"] - 3000
    s2, _ = restart_no_repersist(s, clock)
    assert s2.resume_match() == "armed"


def test_a_resumed_match_drops_a_malformed_hold_target_from_its_saved_config():
    """F469 round 3: restore checks the outer config's KOTH hold target, but `resume_match` takes the saved match's own
    config; a malformed target there must not reach the scorer."""
    s, net, clock, ps, info = persisting_live()
    s._persist_last = 0.0
    s._persist()
    saved = json.loads(s._persist_path.read_text())
    saved["match"]["config"]["scoring"]["hold_target_s"] = "soon"
    s._persist_path.write_text(json.dumps(saved))
    clock["t"] += 20_000
    s2, _net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"
    assert "hold_target_s" not in s2.config["scoring"], s2.config["scoring"]


def test_a_resumed_match_without_a_venue_resumes_outdoors():
    """F546 polish: restore fills a missing venue on the session config, but `resume_match` takes the saved match's own
    config, and compile reads `config["environment"]`. That config gets the same repair."""
    s, net, clock, ps, info = persisting_live()
    s._persist_last = 0.0
    s._persist()
    saved = json.loads(s._persist_path.read_text())
    saved["match"]["config"].pop("environment", None)
    saved["config"].pop("environment", None)
    s._persist_path.write_text(json.dumps(saved))
    clock["t"] += 20_000
    s2, _net2 = restart_no_repersist(s, clock)
    assert s2.resume_match() == "live"
    assert s2.config.get("environment") == "outdoor", s2.config.get("environment")


def test_f487_a_phone_first_back_in_recap_after_a_corrupt_armory_restart_still_binds_and_its_late_facts_count():
    """F487: F468's node-map fallback ran only in play. A phone that first came back in RECAP after an MC restart with a
    corrupt armory bound nobody, and the late death it then flushed was lost."""
    from brx_mcp.mc.fakes import FakeArmory as _FA

    recs = [{"gun_id": f"SN00{i}", "sticker": n, "headset_pin": "1", "ble": {"tail": t}, "gen": "gen2_3", "fw": "v4.32",
             "labeled": True} for i, (n, t) in enumerate([("ALPHA", "FE30"), ("BRAVO", "9498")])]

    class CorruptArmory(_FA):
        last_read_ok = False
        corrupt = {"kept": None, "error": "JSONDecodeError"}

        def list(self):
            return []

    clock = {"t": 1_900_000_000_000}
    net = FakeNet()
    s = Session(FakeCompiler(), net, _FA(recs), store=Store("a", pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"),
                now_ms=lambda: clock["t"])
    s.set_config({"mode": "tdm", "time_limit_s": 600})
    ps = [s.add_player(f"OP{i}", gun_id=f"SN00{i}") for i in range(2)]
    s.set_phase("kit")
    guns = ["ALPHA-FE30", "BRAVO-9498"]
    for i in range(2):
        assert net.simulate_hello(f"node{i}", guns[i]), "control: bound by the armory sticker"
        net.simulate_status(f"node{i}", {"arm_state": "connected", "synced": True, "alive": True, "pending": 0}, clock["t"])
    s.push_config()
    for i in range(2):
        net.simulate_node_message(f"node{i}", "ack_config", {"config_id": s.config["config_id"], "ok": True, "gun_echo": "$LCD"},
                                  clock["t"])
    info = s.start(runway_s=10, force=True)
    clock["t"] = info["go_live_t"] + 1
    s.tick()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    net2 = FakeNet()
    s2 = Session(FakeCompiler(), net2, CorruptArmory(), store=Store("b", pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"),
                 now_ms=lambda: clock["t"])
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot() == 2 and s2.resume_match() == "live"
    assert net2.simulate_hello("node0", guns[0]) is not None, "control: node0 is back in LIVE"
    late_t = clock["t"] + 500
    clock["t"] += 2_000
    s2.control("end")
    assert s2.phase == "recap", "control: the match ended"
    clock["t"] += 2_000
    node = net2.simulate_hello("node1", guns[1])
    assert node is not None and node["player"]["player_id"] == ps[1]["player_id"], "node1 binds from the saved node map"
    net2.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                  "shooter_num": ps[0]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    assert _kills(s2, ps[0]["player_id"]) == 2, "the late death reaches the recap"


def test_f487_the_recap_fallback_never_rebinds_a_node_the_match_unbound():
    """F487 review (Codex): a node evicted in RECAP, or unbound by a utility hello in LIVE, must not be rebound from the
    node map after the whistle with a gun nobody owns; only its own gun binds it again."""
    s, net, clock, ps, info = persisting_live()
    assert net.simulate_hello("stranger", _gun(0)) is None
    assert net.rejected == [("stranger", "gun in use")]
    assert "stranger" not in net.nodes
    clock["t"] += 1_000
    s.control("end")
    assert s.evict_node("node0")
    assert _session_hello(net, "node0", "NOPE-0000") is None, "a node evicted in RECAP"
    assert net.simulate_hello("node0", _gun(0)) is not None, "control: its own gun binds it"

    s, net, clock, ps, info = persisting_live()
    net.simulate_utility_hello("node1")
    assert s.node_player.get("node1") is None, "control: a utility hello unbound it in LIVE"
    clock["t"] += 1_000
    s.control("end")
    assert _session_hello(net, "node1", "NOPE-0000") is None, "a node a utility hello unbound before the whistle"


def test_f487_a_phone_superseded_in_recap_is_not_rebound_after_its_successor_is_evicted():
    """F487 review r2: in RECAP p0 moves from node0 to node9 by gun; the operator evicts node9; the superseded node0 must
    not take p0 back with a gun nobody owns."""
    s, net, clock, ps, info = persisting_live()
    clock["t"] += 1_000
    s.control("end")
    net.simulate_stale("node0", STALE_AFTER_MS)
    assert net.simulate_hello("node9", _gun(0)) is not None, "control: p0 moves to node9 in RECAP"
    assert s.evict_node("node9")
    assert _session_hello(net, "node0", "NOPE-0000") is None


def test_f487_a_utility_hello_before_a_rebind_after_a_restart_still_blocks_the_fallback():
    """F487 review r2: after a restart the node map knows node1 but no phone has re-helloed; a utility hello from node1
    is still an unbind, so node1 cannot come back gun-less as p1's phone."""
    s, net, clock, ps, info = persisting_live()
    clock["t"] += 5_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    net2.simulate_utility_hello("node1")
    assert _session_hello(net2, "node1", "NOPE-0000") is None


def test_f490_a_phone_turned_station_in_live_never_takes_its_player_back_by_the_map():
    """F490 review (Codex): in LIVE a phone says hello as a utility, then comes back as a HUD with a gun nobody owns; the
    node-map fallback must not hand it its old player (F487's unbound record covers it)."""
    s, net, clock, ps, info = persisting_live()
    net.simulate_utility_hello("node1")
    assert _session_hello(net, "node1", "NOPE-0000") is None


def test_f486_the_recap_board_shows_who_holds_each_phone_now():
    """F486: after the whistle the scorer's map is frozen for scoring, and the RECAP board read its connection dots from
    it, so after a debrief handover the first holder looked connected and the new holder stale."""
    s, net, clock, ps, info = persisting_live(3)
    clock["t"] += 1_000
    s.control("end")
    assert s.phase == "recap", "control: the match ended"
    net.simulate_stale("node2", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(2)) is not None, "control: node1 now runs p2's gun"
    net.simulate_status("node1", {"arm_state": "connected", "synced": True, "alive": True, "pending": 0}, clock["t"])
    rows = {r["player_id"]: r for r in s.snapshot()["live"]["rows"]}
    assert rows[ps[1]["player_id"]]["status"] == "stale", ("p1 has no phone now", rows[ps[1]["player_id"]])
    assert rows[ps[2]["player_id"]]["status"] != "stale", ("p2 holds node1 now", rows[ps[2]["player_id"]])


def test_a_restart_with_a_corrupt_armory_still_binds_the_resumed_match_and_credits_its_kills():
    """Cross-lane review #1 (2026-10-04, Critical): a new process with a corrupt (or dismissed) armory has an empty gun
    index, and `_hydrate` found no player for any re-hello: the resumed match's phones stayed unbound and every kill
    after the restart was stored but never credited. The resume's saved node map binds them now."""
    from brx_mcp.mc.fakes import FakeArmory as _FA

    recs = [{"gun_id": f"SN00{i}", "sticker": n, "headset_pin": "1", "ble": {"tail": t}, "gen": "gen2_3", "fw": "v4.32",
             "labeled": True} for i, (n, t) in enumerate([("ALPHA", "FE30"), ("BRAVO", "9498")])]

    class CorruptArmory(_FA):
        last_read_ok = False
        corrupt = {"kept": None, "error": "JSONDecodeError"}

        def list(self):
            return []

    clock = {"t": 1_900_000_000_000}
    net = FakeNet()
    s = Session(FakeCompiler(), net, _FA(recs), store=Store("a", pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"),
                now_ms=lambda: clock["t"])
    s.set_config({"mode": "tdm", "time_limit_s": 600})
    ps = [s.add_player(f"OP{i}", gun_id=f"SN00{i}") for i in range(2)]
    s.set_phase("kit")
    guns = ["ALPHA-FE30", "BRAVO-9498"]
    for i in range(2):
        assert net.simulate_hello(f"node{i}", guns[i]), "control: bound by the armory sticker"
        net.simulate_status(f"node{i}", {"arm_state": "connected", "synced": True, "alive": True, "pending": 0}, clock["t"])
    s.push_config()
    for i in range(2):
        net.simulate_node_message(f"node{i}", "ack_config", {"config_id": s.config["config_id"], "ok": True, "gun_echo": "$LCD"},
                                  clock["t"])
    info = s.start(runway_s=10, force=True)
    clock["t"] = info["go_live_t"] + 1
    s.tick()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    s._persist_path = pathlib.Path(tempfile.mkdtemp()) / "session.json"
    s._persist_last = 0.0
    s._persist()
    net2 = FakeNet()
    s2 = Session(FakeCompiler(), net2, CorruptArmory(), store=Store("b", pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"),
                 now_ms=lambda: clock["t"])
    s2._persist_path = s._persist_path
    assert s2.restore_snapshot() == 2 and s2.resume_match() == "live"
    for i, p in enumerate(ps):
        node = net2.simulate_hello(f"node{i}", guns[i])
        assert node is not None and node["player"]["player_id"] == p["player_id"], f"node{i} binds from the saved node map"
        assert node.get("start"), "and gets the same start back"
    kill(s2, net2, clock, ps, 0, 1, info, seq=2)
    assert _kills(s2, ps[0]["player_id"]) == 2, "the kill after the restart is credited"


def _gun(i):
    return f"GUN-{chr(65 + i)}-{demo_armory()[i]['ble']['tail']}"


def test_the_node_map_fallback_never_gives_a_live_player_to_a_superseded_phone():
    """Cross-lane #1 review H1: after a hot-swap the old node stays in `match.nodes`; a re-hello from it with a gun nobody
    owns must not take the player off the phone that is really in play."""
    s, net, clock, ps, info = persisting_live()
    p = ps[0]
    net.simulate_stale("node0", STALE_AFTER_MS)
    assert net.simulate_hello("node9", _gun(0)) is not None, "control: the same gun on a new phone moves the player"
    assert p["node_id"] == "node9"
    assert _session_hello(net, "node0", "NOPE-0000") is None, "the superseded phone binds nobody"
    assert p["node_id"] == "node9", "and the player stays on the phone in play"


def test_an_evicted_node_is_not_rebound_from_the_match_node_map():
    """Cross-lane #1 review H2."""
    s, net, clock, ps, info = persisting_live()
    assert s.evict_node("node0")
    assert _session_hello(net, "node0", "NOPE-0000") is None, "the evicted node binds nobody"


def test_an_evicted_victims_earlier_deaths_still_score_after_a_restart():
    """Cross-lane review 0.4.19 H1: eviction used to drop the node from `match.nodes`, the map the snapshot and the replay
    use to give stored facts a player, so a kill credited before the evict scored for nobody after a restart."""
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    assert _kills(s, ps[0]["player_id"]) == 1, "control: the kill counts"
    assert s.evict_node("node1")
    clock["t"] += 5_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == 1, "the kill before the evict still scores after the restart"


def test_an_evicted_nodes_facts_after_the_evict_never_score_even_after_a_restart():
    """0.4.19 polish r1: the evicted node stays in the saved map for its earlier facts, but a fact it sends after the evict
    scores for nobody live, so a restart or a replay must not credit it either."""
    s, net, clock, ps, info = persisting_live()
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    assert s.evict_node("node1")
    clock["t"] += 1_000
    kill(s, net, clock, ps, 0, 1, info, seq=2)        # the evicted phone keeps uploading its match
    assert _kills(s, ps[0]["player_id"]) == 1, "control: live, the post-evict fact scores for nobody"
    clock["t"] += 5_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == 1, "the replay agrees with the live board"
    clock["t"] += 1_000
    assert _session_hello(net2, "node1", "NOPE-0000") is None, "control: the evicted phone is back, bound to nobody"
    kill(s2, net2, clock, ps, 0, 1, info, seq=3)      # and after the restart, still nobody
    assert _kills(s2, ps[0]["player_id"]) == 1, "the resumed live scorer does not map the evicted node"


def _evict_gap_cases():
    """(name, steps): each leaves a fact that scored for nobody live, between an evict and the node's rebind by gun."""
    def rebind_after_gap(s, net, clock, ps, info):
        assert s.evict_node("node1")
        clock["t"] += 1_000
        assert _session_hello(net, "node1", "NOPE-0000") is None, "control: back, bound to nobody"
        kill(s, net, clock, ps, 0, 1, info, seq=2)
        clock["t"] += 1_000
        assert net.simulate_hello("node1", _gun(1)) is not None, "control: it rebinds by its gun"

    def evict_rebind_evict(s, net, clock, ps, info):
        rebind_after_gap(s, net, clock, ps, info)
        clock["t"] += 1_000
        assert s.evict_node("node1")

    def mc_clock_steps_back(s, net, clock, ps, info):
        clock["t"] += 10_000
        assert s.evict_node("node1")
        clock["t"] -= 5_000                           # WSL TimeSync (F451)
        kill(s, net, clock, ps, 0, 1, info, seq=2)
    return [("rebind after the gap", rebind_after_gap), ("evict, rebind, evict", evict_rebind_evict),
            ("MC clock steps back", mc_clock_steps_back)]


def test_a_fact_sent_while_evicted_never_scores_whatever_follows_the_evict():
    """0.4.19 polish r2: the mark is set at arrival, so a rebind by gun, a second evict or an MC clock step cannot let a
    replay credit what the live board never did."""
    for name, steps in _evict_gap_cases():
        s, net, clock, ps, info = persisting_live()
        kill(s, net, clock, ps, 0, 1, info, seq=1)
        steps(s, net, clock, ps, info)
        live = _kills(s, ps[0]["player_id"])
        assert live == 1, (name, "control: live, only the kill before the evict", live)
        clock["t"] += 5_000
        s2, _net2 = restart_session(s, clock)
        assert s2.resume_match() == "live", name
        assert _kills(s2, ps[0]["player_id"]) == live, (name, "the replay agrees with the live board")


def test_a_phone_cannot_send_the_evicted_mark_itself():
    """0.4.19 polish r3: the mark is MC's, set or cleared on every stored fact; a body that arrives carrying it is not trusted."""
    s, net, clock, ps, info = persisting_live()
    clock["t"] += 1_000
    net.simulate_event("node1", {"type": "death", "t": clock["t"], "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[0]["player_num"], "shooter_team": 1, "_mc_evicted": True}, clock["t"], seq=1)
    assert _kills(s, ps[0]["player_id"]) == 1, "control: it scores live"
    clock["t"] += 5_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == 1, "and after a restart"


def test_a_rebind_by_gun_in_recap_ends_the_evicted_window():
    """0.4.19 polish r3: a phone evicted in LIVE that rebinds by its gun after the whistle is the real phone again, so a late
    fact it delivers is stored unmarked (the replay keeps it)."""
    s, net, clock, ps, info = persisting_live(3, {"scoring": {"frag_limit": 3, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    late_t = clock["t"] + 500
    assert s.evict_node("node1")
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    kill(s, net, clock, ps, 0, 2, info, seq=2)
    assert s.phase == "recap", "control: the frag cap ended it"
    clock["t"] += 2_000
    assert net.simulate_hello("node1", _gun(1)) is not None, "control: it rebinds by its gun"
    net.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[2]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    late = [r for r in s.store.events(match_id=info["match_id"], kinds=("death",)) if r["node_id"] == "node1"][-1]
    assert not s._after_evict(late), "the late fact from the rebound phone is not marked"


def _late_death_after_the_cap(evict_in_live=False, evict_in_recap=False, rebind=False, handover_in_recap=False,
                              host_end=False, roll=False):
    """p0 kills p1 (node1), then p2 twice for the frag cap. node1 delivers a death it recorded before the whistle late,
    in RECAP. Returns p2's kills."""
    s, net, clock, ps, info = persisting_live(3, {"scoring": {"frag_limit": 3, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    late_t = clock["t"] + 500
    if evict_in_live:
        assert s.evict_node("node1")
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    if host_end:
        clock["t"] += 1_000
        s.control("end")
    else:
        kill(s, net, clock, ps, 0, 2, info, seq=2)
    assert s.phase == "recap", "control: the match ended"
    clock["t"] += 2_000
    if evict_in_recap:
        assert s.evict_node("node1")
    if rebind:
        assert net.simulate_hello("node1", _gun(1)) is not None, "control: it rebinds by its gun"
    if handover_in_recap:
        net.simulate_stale("node2", STALE_AFTER_MS)
        assert net.simulate_hello("node1", _gun(2)) is not None, "control: a debrief handover to p2's gun"
    if roll:
        s.finalise_recap()
        s.next_match()
        assert s.phase == "build", "control: rolled past RECAP"
    net.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[2]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    if roll:
        mid = info["match_id"]
        return next(r["kills"] for r in s._ended[mid]["recap"]["rows"] if r["player_id"] == ps[2]["player_id"])
    return _kills(s, ps[2]["player_id"])


def test_a_late_fact_is_judged_by_the_whistles_bindings():
    """0.4.19 polish r2: a debrief handover, an evict in RECAP after a host END, and a roll past RECAP all leave a late
    death on the player its phone held at the whistle, live and in a replay alike."""
    assert _late_death_after_the_cap(handover_in_recap=True) == 1, "a debrief handover"
    assert _late_death_after_the_cap(host_end=True) == 1, "control: a host END keeps a late death"
    assert _late_death_after_the_cap(host_end=True, evict_in_recap=True) == 1, "an evict in RECAP after a host END (F483)"
    assert _late_death_after_the_cap(roll=True) == 1, "control: after the roll"
    assert _late_death_after_the_cap(roll=True, evict_in_recap=True) == 1, "an evict, then the roll"


def _late_death_with_a_rebind(scenario):
    """p0 kills p1, then p2; host END. node1 (p1's phone) delivers a death by p2 late. Returns p2's kills in the scorer that
    judges the late fact (RECAP's, or the retired one after the roll)."""
    s, net, clock, ps, info = persisting_live(3)
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    late_t = clock["t"] + 500
    if scenario == "stranger first":
        net.simulate_stale("node1", STALE_AFTER_MS)
        assert net.simulate_hello("node9", _gun(1)) is not None, "control: a stranger claims p1's gun"
        assert s.evict_node("node9")
    else:
        assert s.evict_node("node1")
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    clock["t"] += 1_000
    s.control("end")
    assert s.phase == "recap", "control: the match ended"
    clock["t"] += 2_000
    if scenario == "rebind after the roll":
        s.finalise_recap()
        s.next_match()
    elif scenario == "spare first":
        assert net.simulate_hello("node8", _gun(1)) is not None, "control: a spare phone binds p1's gun first"
        net.simulate_stale("node8", STALE_AFTER_MS)
    elif scenario == "stranger first":
        assert net.simulate_hello("node9", _gun(1)) is not None, "control: the evicted stranger is back first"
        net.simulate_stale("node9", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(1)) is not None, "control: p1's own phone binds by its gun"
    net.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[2]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    sc = scorer_of(s) if s.phase == "recap" else s.retired.scorer
    assert [n for n, q in sc.node_player.items() if q == ps[1]["player_id"]] == ["node1"], \
        (scenario, "only p1's latest phone speaks for p1 now", sc.node_player)
    return next(r["kills"] for r in sc.rows() if r["player_id"] == ps[2]["player_id"])


def test_a_player_with_no_phone_at_the_whistle_takes_their_latest_binding_after_it():
    """0.4.19 polish r3: a player whose phone was unbound at the whistle gets the LATEST phone bound to them afterwards, in
    RECAP and after the roll; the bindings the whistle saw never move."""
    for scenario in ("rebind after the roll", "spare first", "stranger first"):
        assert _late_death_with_a_rebind(scenario) == 1, scenario


def test_a_phone_back_after_a_restart_and_the_roll_reaches_the_retired_recap():
    """0.4.19 polish r3: MC restarts mid-LIVE; node1 has not re-helloed by the END; the operator rolls; node1 comes back
    and flushes a late death. It reaches the finished match's recap."""
    s, net, clock, ps, info = persisting_live(3)
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    late_t = clock["t"] + 500
    clock["t"] += 2_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    for i in (0, 2):
        net2.simulate_hello(f"node{i}", _gun(i))
    clock["t"] += 1_000
    s2.control("end")
    s2.finalise_recap()
    s2.next_match()
    assert net2.simulate_hello("node1", _gun(1)) is not None, "control: node1 is back by its gun"
    net2.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                  "shooter_num": ps[2]["player_num"], "shooter_team": 1}, clock["t"], seq=5)
    assert next(r["kills"] for r in s2.retired.scorer.rows() if r["player_id"] == ps[2]["player_id"]) == 1


def test_a_phone_handed_over_in_the_debrief_never_rewrites_its_first_holders_row():
    """0.4.19 polish r3 (Codex): a status body names no player, so in RECAP a phone now running p2 must not set p1's shots
    on the finished match's frozen map."""
    s, net, clock, ps, info = persisting_live(3)
    clock["t"] += 1_000
    s.control("end")
    p1 = ps[1]["player_id"]
    shots = scorer_of(s).stats[p1].shots
    net.simulate_stale("node2", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(2)) is not None, "control: a debrief handover to p2's gun"
    net.simulate_status("node1", {"arm_state": "connected", "synced": True, "alive": True, "pending": 0, "shots": 99,
                                  "match_id": info["match_id"]}, clock["t"])
    assert scorer_of(s).stats[p1].shots == shots, "p1's row is the match's, not the phone's new holder's"


def test_a_late_death_from_a_phone_evicted_and_rebound_reaches_the_recap():
    """F-review (d), 0.4.19: the evict forgot that node1 synced before go-live, so after a rebind its own `t` was no longer
    trusted, the late death was judged on arrival, after the whistle, and never reached the recap."""
    assert _late_death_after_the_cap() == 1, "control: a late death counts"
    assert _late_death_after_the_cap(evict_in_live=True, rebind=True) == 1


def test_an_evict_in_recap_keeps_the_phones_late_facts():
    """F483 (brx1, 2026-10-05; Tony to confirm): the facts happened in play, so an evict after the whistle voids nothing."""
    assert _late_death_after_the_cap(evict_in_recap=True) == 1


def test_a_phone_handed_to_another_player_keeps_its_earlier_facts_on_the_first_player():
    """F-review (a), 0.4.19: `match.nodes` was last-write-wins, so after node1 moved from p1 to p2 a replay bound every
    node1 fact to p2, and p1's earlier death (p0's kill) was dropped as a mismatched claim."""
    s, net, clock, ps, info = persisting_live(3)
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    assert _kills(s, ps[0]["player_id"]) == 1, "control: the kill counts"
    clock["t"] += 1_000
    net.simulate_stale("node2", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(2)) is not None, "control: the phone now runs p2's gun"
    assert s.node_player["node1"] == ps[2]["player_id"]
    clock["t"] += 5_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == 1, "the replay keeps p1's death on p1"


def test_a_stale_claim_flushed_after_a_handover_scores_for_nobody_in_a_replay_too():
    """F-review (a) polish r1: a fact queued while node1 held p1 and flushed after node1 moved to p2 still claims p1. Live
    drops it as a mismatch; the replay must agree (it used to credit p1, and with a frag cap a restart ended a match the
    field was still playing)."""
    s, net, clock, ps, info = persisting_live(3, {"scoring": {"frag_limit": 2, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    clock["t"] += 1_000
    net.simulate_stale("node2", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(2)) is not None, "control: the handover"
    stale_t = clock["t"] - 500
    clock["t"] += 1_000
    net.simulate_event("node1", {"type": "death", "t": stale_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[0]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    assert _kills(s, ps[0]["player_id"]) == 1 and s.phase == "live", "control: live drops the stale claim"
    clock["t"] += 5_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live", "the restart does not end the match"
    assert _kills(s2, ps[0]["player_id"]) == 1


def test_a_fact_from_a_node_a_utility_hello_unbound_scores_for_nobody_in_a_replay():
    """F481: a utility hello unbinds the player mid-match but the node stays in the match's map; a fact it sends after
    that scored for nobody live, and the replay agrees."""
    s, net, clock, ps, info = persisting_live(3)
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    clock["t"] += 1_000
    net.simulate_utility_hello("node1")
    assert s.node_player.get("node1") is None, "control: the node is a station now"
    kill(s, net, clock, ps, 0, 1, info, seq=2)
    live = _kills(s, ps[0]["player_id"])
    clock["t"] += 5_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _kills(s2, ps[0]["player_id"]) == live, ("the replay agrees with the live board", live)


def test_a_node_unbound_in_live_gets_no_holder_for_a_late_fact_in_recap():
    """0.4.19 polish r2: the RECAP fallback to the match's binding is for an evict AFTER the whistle (F483) only. A node a
    utility hello unbound during LIVE was rejected live, and its late fact must not be credited by a recap replay."""
    s, net, clock, ps, info = persisting_live(3, {"scoring": {"frag_limit": 3, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 1, info, seq=1)
    late_t = clock["t"] + 500
    clock["t"] += 1_000
    net.simulate_utility_hello("node1")
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    kill(s, net, clock, ps, 0, 2, info, seq=2)
    assert s.phase == "recap", "control: the frag cap ended it"
    clock["t"] += 2_000
    net.simulate_event("node1", {"type": "death", "t": late_t, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[2]["player_num"], "shooter_team": 1}, clock["t"], seq=2)
    late = [r for r in s.store.events(match_id=info["match_id"], kinds=("death",)) if r["node_id"] == "node1"][-1]
    assert late["body"].get("_mc_holder") is None, "no holder: it was not bound when it arrived, nor evicted after the whistle"


def test_an_after_the_whistle_death_stays_on_its_victim_after_the_phone_changes_hands():
    """0.4.19 polish r2: `after_end` reads the victim through the scorer's map, which MC used to keep current through a
    debrief handover, so a post-whistle death showed on the new holder. The map is frozen at the whistle now."""
    s, net, clock, ps, info = persisting_live(3, {"scoring": {"frag_limit": 2, "win_by": "kills"}})
    kill(s, net, clock, ps, 0, 2, info, seq=1)
    kill(s, net, clock, ps, 0, 2, info, seq=2)
    assert s.phase == "recap", "control: the frag cap ended it"
    clock["t"] += 2_000
    net.simulate_event("node1", {"type": "death", "t": clock["t"], "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                                 "shooter_num": ps[0]["player_num"], "shooter_team": 1}, clock["t"], seq=1)
    by = scorer_of(s).after_end()["by_player"]
    assert by.get(ps[1]["player_id"], {}).get("deaths") == 1, ("control: the after-whistle death is p1's", by)
    net.simulate_stale("node2", STALE_AFTER_MS)
    assert net.simulate_hello("node1", _gun(2)) is not None, "control: the phone now runs p2's gun (a debrief handover)"
    by = scorer_of(s).after_end()["by_player"]
    assert by.get(ps[1]["player_id"], {}).get("deaths") == 1 and ps[2]["player_id"] not in by, by


def test_a_bind_in_play_moves_the_players_current_node():
    """0.4.19 polish r1: after a resume, a player who moves to a third phone by gun has THAT phone as current; evicting it
    must not hand the player back to the phone they left."""
    s, net, clock, ps, info = persisting_live()
    net.simulate_stale("node0", STALE_AFTER_MS)
    assert net.simulate_hello("node9", _gun(0)) is not None, "control: the hot-swap"
    clock["t"] += 20_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert net2.simulate_hello("node10", _gun(0)) is not None, "control: the third phone binds by gun"
    assert s2.evict_node("node10")
    assert _session_hello(net2, "node9", "NOPE-0000") is None, "the phone the player left binds nobody"


def test_a_malformed_node_map_in_the_snapshot_never_crashes_the_resume():
    """0.4.19 polish r1: `resume_match` runs unguarded at startup; a hostile or damaged snapshot field is dropped."""
    for bad in (5, "node0", None, [1, 2]):
        s, net, clock, ps, info = persisting_live()
        s._persist_last = 0.0
        s._persist()
        saved = json.loads(s._persist_path.read_text())
        for key in ("evicted_nodes", "current_nodes", "node_player", "synced_at_lobby", "joined_t"):
            saved["match"][key] = bad
        s._persist_path.write_text(json.dumps(saved))
        clock["t"] += 5_000
        s2, _net2 = restart_no_repersist(s, clock)
        assert s2.resume_match() == "live", bad


def test_an_evicted_node_stays_out_after_a_restart():
    """Cross-lane review 0.4.19 H1: the evicted mark is saved, so a new process does not rebind the node by the map."""
    s, net, clock, ps, info = persisting_live()
    assert s.evict_node("node0")
    clock["t"] += 5_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _session_hello(net2, "node0", "NOPE-0000") is None, "the evicted node binds nobody after a restart"


def test_a_second_restart_before_the_phones_return_still_binds_only_the_current_phone():
    """Cross-lane review 0.4.19 H2: the resume's own snapshot wrote `current_nodes` from the live map only, which is empty
    before any phone re-hellos, so a second restart lost the rule and the superseded phone took the player."""
    s, net, clock, ps, info = persisting_live()
    net.simulate_stale("node0", STALE_AFTER_MS)
    assert net.simulate_hello("node9", _gun(0)) is not None and ps[0]["node_id"] == "node9", "control: the hot-swap"
    clock["t"] += 20_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    clock["t"] += 5_000
    s3, net3 = restart_session(s2, clock)
    assert s3.resume_match() == "live"
    assert _session_hello(net3, "node0", "NOPE-0009") is None, "the old phone, first back, binds nobody"
    node = _session_hello(net3, "node9", "NOPE-0000")
    assert node is not None and node["player"]["player_id"] == ps[0]["player_id"], "the current phone binds"


def test_after_a_restart_only_the_swapped_players_current_phone_takes_them_back():
    """Cross-lane #1 review M1: both phones of a hot-swapped player sit in the saved node map; after a restart the old one,
    re-helloing first, must not win."""
    s, net, clock, ps, info = persisting_live()
    net.simulate_stale("node0", STALE_AFTER_MS)
    assert net.simulate_hello("node9", _gun(0)) is not None and ps[0]["node_id"] == "node9", "control: the hot-swap"
    clock["t"] += 20_000
    s2, net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert _session_hello(net2, "node0", "NOPE-0009") is None, "the old phone, first back, binds nobody"
    node = _session_hello(net2, "node9", "NOPE-0000")
    assert node is not None and node["player"]["player_id"] == ps[0]["player_id"], "the current phone binds"


def test_a_resumed_live_match_keeps_its_node_bindings_and_writes_them_into_its_own_snapshots():
    """A19 (brx5's review): `resume_match` restores `match.nodes` from the snapshot, so the new process's own snapshots
    still bind each node to its player before any phone re-hellos. Setting it to {} on resume used to fail nothing."""
    s, net, clock, ps, info = persisting_live()
    bound = dict(s.match.nodes)
    assert bound, "control: the live match bound its nodes"
    clock["t"] += 20_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert s2.match.nodes == bound, "the resumed match keeps every node binding"
    s2._persist_last = 0.0
    s2._persist()                                    # before any phone re-hellos
    saved = json.loads(s2._persist_path.read_text())
    assert all(saved["match"]["node_player"].get(n) == p for n, p in bound.items()), \
        "the new process's own snapshot still names each node's player"


def test_a_resumed_live_match_keeps_which_nodes_synced_before_go_live():
    """A19: `synced_at_lobby` (A5.7: a node synced before go-live keeps its own fact times) survives a resume. Dropping
    its restore used to fail nothing."""
    s, net, clock, ps, info = persisting_live()
    synced = {n for n, v in s.synced_at_lobby.items() if v}
    assert synced, "control: the nodes synced before the match went live"
    clock["t"] += 20_000
    s2, _net2 = restart_session(s, clock)
    assert s2.resume_match() == "live"
    assert {n for n, v in s2.synced_at_lobby.items() if v} == synced, "the resumed match keeps the pre-live sync record"
