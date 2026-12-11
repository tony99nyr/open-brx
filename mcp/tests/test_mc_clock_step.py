"""F474: a phone whose wall clock steps AFTER its clock sync stamps every later fact off by the step, and MC
used to trust that stamp. MC now watches the drift (`env.t - t_recv`) of every LIVE status and time_req, marks
a node whose drift stepped as clock-suspect, scores its facts at arrival, and asks the phone to re-sync with
`control{clock_resync}`. Every behaviour test below has a control: a node that did not step.
"""
from _session import scorer_of
from _session import head_of
import pathlib
import random
import tempfile

from _powerups import powerup_action, powerup_feed, powerup_live, powerup_pickup, powerup_session, powerup_station
from _session import go_live_stored as _go_live, persisting_live, restart_session

from brx_mcp.mc.clockwatch import MC_STEP_QUIET_MS, ClockWatch
from brx_mcp.mc.fakes import demo_armory
from brx_mcp.mc.types import CLOCK_RESYNC_MIN_GAP_MS, CLOCK_STEP_MS

NODE = "node0"


def go_live_wired(*a, **kw):
    """`go_live_stored` (shared), with MC's monotonic clock following the fake wall clock (F474 polish 2:
    MC reads wall minus monotonic to see its OWN clock step, and the real monotonic clock does not follow a fake one)."""
    s, net, clock, ps, info = _go_live(*a, **kw)
    _wire_mono(s, clock)
    return s, net, clock, ps, info


def _wire_mono(s, clock, off=None):
    off = off if off is not None else {"v": 0}
    s.mono_ms = lambda: (clock["t"] if isinstance(clock, dict) else clock.t) - off["v"]
    s._mono_off = off


def _resyncs(net, nid=NODE):
    return [b for n, k, b in net.pushed if n == nid and k == "control" and b.get("cmd") == "clock_resync"]


def _sample(s, net, clock, step_ms, dt_ms=2000, kind="status", jitter=0):
    """The phone sends one live message `dt_ms` after the last. Its clock reads `step_ms` ahead of MC's."""
    clock["t"] += dt_ms
    t_recv = clock["t"]
    t = t_recv + step_ms + jitter
    if kind == "status":
        net.simulate_status(NODE, {"arm_state": "live", "synced": True, "alive": True, "pending": 0,
                                   "match_id": head_of(s)["match_id"]}, t_recv, t=t)
    else:
        net.simulate_time_req(NODE, t, t_recv)


def _burst(net, clock, step_ms=0, nid=NODE):
    """The phone's burst of five time_req, back to back, then the time MC gives the replies to land."""
    for _ in range(5):
        net.simulate_time_req(nid, clock["t"] + step_ms, clock["t"])
        clock["t"] += 20
    clock["t"] += 1200


def _baseline(s, net, clock, n=5):
    _burst(net, clock)
    for i in range(n):
        _sample(s, net, clock, 0, kind="time_req" if i % 2 else "status")


def _death_at(net, clock, ps, info, t, seq):
    """node0 dies to node1's shot; the fact carries the phone's own time `t`."""
    net.simulate_event(NODE, {"type": "death", "t": t, "match_id": info["match_id"], "player_id": ps[0]["player_id"],
                              "shooter_num": ps[1]["player_num"], "shooter_team": 1, "seq": seq}, clock["t"], seq=seq)


def _kill_times(s):
    return [k["t"] for k in scorer_of(s).kills]


def test_a_forward_step_marks_the_node_suspect_after_two_samples_and_asks_for_one_resync():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    assert not s.clock_watch.suspect(NODE) and _resyncs(net) == [], "control: a steady phone is trusted"
    last_on = clock["t"]
    _sample(s, net, clock, 60_000)
    assert not s.clock_watch.suspect(NODE), "one shifted sample is not a step"
    _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE)
    assert s.clock_watch.windows[NODE][-1]["since"] == last_on, "F705: suspect from the LAST sample on the level"
    for _ in range(3):
        _sample(s, net, clock, 60_000)          # still inside the 10 s rate limit
    assert len(_resyncs(net)) == 1, "exactly one clock_resync inside the rate-limit gap"
    assert _resyncs(net) == [{"cmd": "clock_resync"}]
    # a phone that ignores it is asked again, but never more than once per gap
    _sample(s, net, clock, 60_000, dt_ms=CLOCK_RESYNC_MIN_GAP_MS)
    assert len(_resyncs(net)) == 2


def test_a_backward_step_is_a_step_too():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _sample(s, net, clock, -60_000)
    _sample(s, net, clock, -60_000)
    assert s.clock_watch.suspect(NODE) and len(_resyncs(net)) == 1
    assert s.clock_watch.windows[NODE][-1]["shift"] < -CLOCK_STEP_MS


def test_a_suspect_node_s_facts_are_scored_at_arrival_and_a_steady_node_s_at_its_own_time():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    clock["t"] += 500
    own = clock["t"] - 400                       # control: a steady phone's own time (a little before arrival)
    _death_at(net, clock, ps, info, own, seq=1)
    assert _kill_times(s) == [own], _kill_times(s)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    clock["t"] += 500
    _death_at(net, clock, ps, info, clock["t"] + 60_000, seq=2)
    assert _kill_times(s)[-1] == clock["t"], "scored at t_recv, not at the stepped time"
    # the replay of the stored facts (a restart, a late fact) scores the same times in the same order
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [(k["killer"], k["victim"], k["t"]) for k in sc.kills] == \
        [(k["killer"], k["victim"], k["t"]) for k in scorer_of(s).kills]


def test_one_late_status_and_a_queued_burst_are_not_a_step():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _sample(s, net, clock, -9_000)               # one delayed message: its drift is far more negative
    _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE) and _resyncs(net) == []
    # a backhaul queue flushed at once: many statuses stamped seconds apart, all received in the same instant
    t_recv = clock["t"] + 1000
    for k in range(6):
        net.simulate_status(NODE, {"arm_state": "live", "synced": True, "alive": True, "pending": 0},
                            t_recv, t=t_recv - 30_000 + k * 2000)
    assert not s.clock_watch.suspect(NODE) and _resyncs(net) == []
    clock["t"] = t_recv
    _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE), "the next live message is on the old level again"


def test_jitter_of_400_ms_is_not_a_step():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    rng = random.Random(474)
    for _ in range(60):
        _sample(s, net, clock, 0, jitter=rng.randint(-400, 400))
    assert not s.clock_watch.suspect(NODE) and _resyncs(net) == []


def test_after_the_phone_re_syncs_the_node_clears_and_its_own_time_is_trusted_again():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE)
    _sample(s, net, clock, 0)                    # the phone's re-sync lands: back on MC's clock
    assert s.clock_watch.suspect(NODE), "one sample back is not enough to clear"
    _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE)
    w = s.clock_watch.windows[NODE][-1]
    assert w["until"] is not None and w["until"] > w["since"]
    clock["t"] += 500
    own = clock["t"] - 300
    _death_at(net, clock, ps, info, own, seq=3)
    assert _kill_times(s)[-1] == own, "trusted again after the clear"
    # a fact stamped inside the stepped window, flushed after the clear, still reads as stepped
    stepped_t = w["since"] + 1000 + w["shift"]
    assert s.clock_watch.stepped(NODE, stepped_t, clock["t"])
    assert not s.clock_watch.stepped(NODE, own, clock["t"])
    # and a phone that never re-syncs stays suspect
    s2, net2, clock2, ps2, info2 = go_live_wired(2, "ffa")
    _baseline(s2, net2, clock2)
    for _ in range(12):
        _sample(s2, net2, clock2, 60_000)
    assert s2.clock_watch.suspect(NODE)


def test_the_suspect_state_survives_arestart_session():
    s, net, clock, ps, info = persisting_live()
    _wire_mono(s, clock)
    _baseline(s, net, clock)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE)
    since = s.clock_watch.windows[NODE][-1]["since"]
    clock["t"] += 3000
    s2, net2 = restart_session(s, clock)
    _wire_mono(s2, clock)
    assert s2.resume_match() == "live"
    assert s2.clock_watch.suspect(NODE) and s2.clock_watch.windows[NODE][-1]["since"] == since
    # the restarted MC scores the node's next fact at arrival as well
    from brx_mcp.mc.fakes import demo_armory
    for i in range(2):
        net2.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-{demo_armory()[i]['ble']['tail']}")
    clock["t"] += 500
    s2.net.simulate_event(NODE, {"type": "death", "t": clock["t"] + 60_000, "match_id": info["match_id"],
                                 "player_id": ps[0]["player_id"], "shooter_num": ps[1]["player_num"],
                                 "shooter_team": 1}, clock["t"], seq=9)
    assert _kill_times(s2)[-1] == clock["t"]


def test_the_watch_alone_judges_a_window_by_arrival_and_by_stepped_time():
    w = ClockWatch()
    for k in range(5):
        assert w.sample("n", 0, 1000 * k) == []
    assert w.sample("n", 60_000, 10_000) == []
    assert w.sample("n", 60_000, 12_000) == ["suspect"]
    assert w.stepped("n", 0, 11_000) and w.stepped("n", 0, 99_000), "an open window covers every later arrival"
    assert not w.stepped("n", 5_000, 3_000), "before the last sample on the level"
    assert w.stepped("n", 5_000, 9_000), "F705: after the last sample on the level, before the first shifted one"
    assert w.sample("n", 0, 14_000) == [] and w.sample("n", 0, 16_000) == ["cleared"]
    assert w.stepped("n", 0, 13_000) and not w.stepped("n", 0, 17_000)
    snap = w.to_snapshot()
    w2 = ClockWatch()
    w2.restore(snap)
    assert w2.windows == w.windows
    w2.restore({"x": [{"since": "bad"}], 5: 1})
    assert "x" not in w2.windows


def _pu_burst(s, clock, nid="phone-0"):
    for _ in range(5):
        s.net.simulate_time_req(nid, clock.t, clock.t)
        clock.t += 20
    clock.t += 1200


def _pu_phone_samples(s, clock, step_ms, n=3, nid="phone-0"):
    """Live statuses from a powerup-test phone: one every 2 s, its clock `step_ms` ahead of MC's."""
    for _ in range(n):
        clock.t += 2_000
        s.net.simulate_status(nid, {"arm_state": "live", "synced": True, "alive": True, "pending": 0,
                                    "match_id": head_of(s)["match_id"]}, clock.t, t=clock.t + step_ms)


def _backward_gap_kill(seq=1, step=-60_000):
    """A synced phone, steady, whose clock steps BACK by `step`; its kill lands in the confirmation gap, dated at the
    stepped time, so the live scorer (and its feed row) read a time a minute early. Returns the session and the edits."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    clock["t"] += 120_000
    _baseline(s, net, clock)
    edits = []
    s.on_feed_edit(lambda e: edits.append(dict(e)))
    _sample(s, net, clock, step)
    clock["t"] += 500
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival + step, seq=seq)
    return s, net, clock, ps, info, edits, arrival


def _kill_rows(s):
    return [e for e in s.feed if e.get("kind") == "kill"]


def test_f475_a_rescore_re_dates_the_feed_row_of_a_moved_kill_once_in_place():
    s, net, clock, ps, info, edits, arrival = _backward_gap_kill()
    row = _kill_rows(s)[0]
    stepped_s, fid = row["t_match_s"], row["id"]
    assert stepped_s == (arrival - 60_000 - scorer_of(s).go_live_t) // 1000, "the live row reads the stepped time"
    n = len(s.feed)
    _sample(s, net, clock, -60_000)                       # confirmed: the board is re-derived
    assert s.clock_watch.suspect(NODE)
    arrival_s = (arrival - scorer_of(s).go_live_t) // 1000
    assert _kill_times(s) == [arrival] and arrival_s != stepped_s
    assert len(edits) == 1, edits
    assert edits[0]["id"] == fid and edits[0]["t_match_s"] == arrival_s
    rows = _kill_rows(s)
    assert len(rows) == 1 and rows[0]["id"] == fid and rows[0]["t_match_s"] == arrival_s, "edited in place, not duplicated"
    assert len(s.feed) == n, "the rescore adds no row"


def test_f475_a_row_outside_the_window_gets_no_edit():
    s, net, clock, ps, info, edits, arrival = _backward_gap_kill()
    # a kill by the steady node1 (no step): scored at its own time, in the same match
    net.simulate_event("node1", {"type": "death", "t": clock["t"] + 1, "match_id": info["match_id"],
                                 "player_id": ps[1]["player_id"], "shooter_num": ps[0]["player_num"],
                                 "shooter_team": 1, "seq": 1}, clock["t"] + 1, seq=1)
    assert len(_kill_rows(s)) == 2
    other = [e for e in _kill_rows(s) if e["t_match_s"] != (arrival - 60_000 - scorer_of(s).go_live_t) // 1000]
    assert len(other) == 1
    before = dict(other[0])
    _sample(s, net, clock, -60_000)
    assert len(edits) == 1 and edits[0]["id"] != before["id"], "only the moved row is edited"
    assert [e for e in _kill_rows(s) if e["id"] == before["id"]][0] == before


def test_f475_a_restart_after_the_rescore_shows_the_corrected_time():
    s, net, clock, ps, info = persisting_live(2)
    _wire_mono(s, clock)
    _baseline(s, net, clock)
    clock["t"] += 120_000
    _sample(s, net, clock, -60_000)
    clock["t"] += 500
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival - 60_000, seq=1)
    _sample(s, net, clock, -60_000)
    want = (arrival - scorer_of(s).go_live_t) // 1000
    assert [e["t_match_s"] for e in _kill_rows(s)] == [want]
    s2, _ = restart_session(s, clock)
    assert [e["t_match_s"] for e in _kill_rows(s2)] == [want], "the snapshot carries the corrected row"
    assert [e["id"] for e in _kill_rows(s2)] == [e["id"] for e in _kill_rows(s)]


def test_a_stepped_phone_takes_a_powerup_once_and_in_the_spawn_it_was_at():
    """F474 on the F473 path: a pickup fact names its spawn from its own time plus `next_spawn_in_s`. A phone whose
    clock stepped back by a spawn interval names the spawn BEFORE: the take was booked there (a TOOK line for a
    spawn nobody took) and the item that was really taken stayed on the shelf."""
    for step in (-60_000, 60_000):
        s, clock = powerup_session()
        _wire_mono(s, clock)
        powerup_station(s, "u1", 5, "overshield")
        go = powerup_live(s, clock)
        clock.t = go + 70_000
        s.tick()
        _pu_burst(s, clock)
        _pu_phone_samples(s, clock, 0, n=5)          # the phone is steady: spawn 1 (go+60 s) is still on the shelf
        _pu_phone_samples(s, clock, step_ms=step, n=3)
        assert s.clock_watch.suspect("phone-0") == True
        clock.t = go + 121_000
        s.tick()                                      # spawn 2 is on the shelf; nobody took spawn 1
        powerup_pickup(s, clock, 5, seq=1, t=clock.t + step, next_spawn_in_s=59)
        took = [line for line in powerup_feed(s) if "TOOK" in line]
        assert len(took) == 1, (step, took)
        assert s._station_view("u1")["item_available"] is False, f"step {step}: the take hit the wrong spawn"
        powerup_pickup(s, clock, 5, seq=2, t=clock.t + step, next_spawn_in_s=59)
        assert len([line for line in powerup_feed(s) if "TOOK" in line]) == 1, "a second report books nothing"


def test_a_steady_phone_takes_a_powerup_as_before():
    s, clock = powerup_session()
    _wire_mono(s, clock)
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 70_000
    s.tick()
    _pu_burst(s, clock)
    _pu_phone_samples(s, clock, 0, n=8)
    assert not s.clock_watch.suspect("phone-0")
    clock.t = go + 121_000
    s.tick()
    powerup_pickup(s, clock, 5, seq=1, next_spawn_in_s=59)
    assert len([line for line in powerup_feed(s) if "TOOK" in line]) == 1
    assert s._station_view("u1")["item_available"] is False


# --------------------------------------------------------------------------- polish round 1
def test_a_phone_that_joins_with_a_stale_offset_and_then_re_syncs_is_never_suspect():
    """The connect burst of a phone with a SAVED offset (another MC host, an old session) is all at the stale level.
    That is not a baseline: the correct sync that follows used to look like a step and the node stayed suspect."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    net.simulate_hello(NODE, f"GUN-A-{demo_armory()[0]['ble']['tail']}")
    _sample(s, net, clock, 20_000, dt_ms=50)       # the heartbeat that leaves with the hello
    _burst(net, clock, step_ms=20_000)             # the connect burst, stamped with the stale 20 s offset
    for _ in range(8):
        _sample(s, net, clock, 0)                  # the burst's replies landed: the phone is on MC's clock
    assert not s.clock_watch.suspect(NODE) and not s.clock_watch.windows.get(NODE)
    assert _resyncs(net) == []


def test_f702_a_first_join_whose_clock_steps_after_its_burst_is_suspect_not_a_baseline():
    """F702 (chaos koth-12p-stations seed 1054): a phone with no level yet (a first join, or any join after MC restarted)
    whose clock steps back between its burst and the end of its gate. Its first samples used to become its baseline, so
    MC trusted its stepped fact times and never asked it to re-sync. The check runs against the burst's own level."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    net.simulate_hello(NODE, f"GUN-A-{demo_armory()[0]['ble']['tail']}")
    _sample(s, net, clock, 0, dt_ms=50)
    _burst(net, clock)                                 # the burst lands on MC time
    _sample(s, net, clock, -240_000)                   # the sample that closes the gate: the clock has stepped
    assert s.clock_watch.pending(NODE), "a take scores at arrival while the post-gate check holds a shifted sample"
    _sample(s, net, clock, -240_000)
    _sample(s, net, clock, -240_000)
    w = s.clock_watch.windows.get(NODE) or []
    assert s.clock_watch.suspect(NODE) and len(w) == 1 and not w[0].get("gate"), w
    assert len(_resyncs(net)) == 1
    _burst(net, clock)                                 # it answers the push and is on MC time again
    for _ in range(3):
        _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE)


def test_f702_the_post_gate_verdict_for_each_way_a_phone_comes_back():
    """F702, the one rule: after its gate a node is suspect when its level left BOTH its burst's level (or its old level)
    AND the synced band (no more than SYNCED_LAG_MS behind MC time, never more than CLOCK_STEP_MS ahead)."""
    from brx_mcp.mc.clockwatch import SYNCED_LAG_MS
    cases = [  # (old level or None for a first join, burst drifts, post-gate level, suspect, gate window)
        (None, [0] * 5, 0, False, False),                          # a clean first join
        (None, [0] * 5, -5_000, False, False),                     # a slow uplink is not a step
        (None, [20_000] * 5, 0, False, False),                     # a stale saved offset the burst fixed
        (None, [20_000] * 5, -5_000, False, False),                # ...on a slow uplink
        (None, [0] * 5, -240_000, True, False),                    # stepped back after the burst (seed 1054)
        (None, [0] * 5, 60_000, True, False),                      # stepped forward after the burst
        (None, [0, 0, -240_000, -240_000, -240_000], -240_000, True, False),   # stepped inside the burst
        (None, [0] * 5, -SYNCED_LAG_MS + 1_000, False, False),     # inside the band
        (0, [0] * 5, 0, False, False),                             # a normal reconnect
        (-20_000, [-20_000] * 5, 0, False, True),                  # F476: the burst fixed a stale old level
        (0, [0] * 5, -240_000, True, False),                       # a reconnect that stepped after its burst
    ]
    for old, burst, level, suspect, gate in cases:
        w = ClockWatch()
        t = 0
        if old is not None:
            for _ in range(5):
                t += 1_000
                w.sample("n", old, t)
        t += 1_000
        w.connect("n", t)
        for d in burst:
            w.sample("n", d, t, kind="time_req")
            t += 20
        t += 1_200
        w.sample("n", level, t)                         # the gate's own sample
        for _ in range(3):
            t += 1_000
            w.sample("n", level, t)
        ws = w.windows.get("n") or []
        case = (old, burst, level)
        assert w.suspect("n") is suspect, case
        assert bool(ws and ws[-1].get("gate")) is gate, (case, ws)


def test_f702_a_slow_uplink_phone_clears_after_its_resync():
    """Review round 5: a phone whose statuses sit 5 s behind steps back 240 s after its burst. After the re-sync it reads
    -5 s again, inside the synced band, so it clears; rule (2) used to want a drift near 0 and held it for ever."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    net.simulate_hello(NODE, f"GUN-A-{demo_armory()[0]['ble']['tail']}")
    _sample(s, net, clock, 0, dt_ms=50)
    _burst(net, clock)
    for _ in range(4):
        _sample(s, net, clock, -240_000)
    assert s.clock_watch.suspect(NODE) and len(_resyncs(net)) == 1
    _burst(net, clock, step_ms=-5_000)                 # the re-sync burst, on the slow uplink
    for _ in range(3):
        _sample(s, net, clock, -5_000)
    assert not s.clock_watch.suspect(NODE)


def test_a_split_post_gate_check_that_comes_back_to_its_level_is_not_a_step():
    """Review round 4: two late heartbeats around one on time (off, near, off) are not a step. The split post-gate check
    keeps its samples in order, so the one back near the level starts the evidence again, as the F474 path does."""
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k)
    w.connect("n", 10_000)
    t = 10_000
    for _ in range(5):
        w.sample("n", 0, t, kind="time_req")
        t += 20
    t += 1200
    w.sample("n", 0, t)                                # the gate's own sample
    for d in (-4_000, -100, -4_000):
        t += 1_000
        assert w.sample("n", d, t) == []
    assert not w.suspect("n") and not w.windows.get("n")


def test_f702_a_step_inside_the_burst_is_checked_against_mc_time():
    """F702, Codex review: a clock that steps in the middle of the five time_req leaves no one burst level. The median
    of [0, 0, -240 s, -240 s, -240 s] is the stepped level, which must not pass the check as the node's own."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    net.simulate_hello(NODE, f"GUN-A-{demo_armory()[0]['ble']['tail']}")
    _sample(s, net, clock, 0, dt_ms=50)
    for step in (0, 0, -240_000, -240_000, -240_000):
        net.simulate_time_req(NODE, clock["t"] + step, clock["t"])
        clock["t"] += 20
    clock["t"] += 1200
    for _ in range(4):
        _sample(s, net, clock, -240_000)
    assert s.clock_watch.suspect(NODE) and len(_resyncs(net)) == 1


def test_f702_a_reconnect_whose_clock_steps_after_its_burst_is_suspect_not_a_gate_shift():
    """F702, the reconnect form: the burst lands on the old level, then the clock steps. That is not the F476 offset
    move (a burst that fixed a stale offset ends near MC time), so the stepped level never becomes the baseline."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _reconnect(s, net, clock)
    _sample(s, net, clock, 0, dt_ms=50)
    _burst(net, clock)
    for _ in range(4):
        _sample(s, net, clock, -240_000)
    w = s.clock_watch.windows.get(NODE) or []
    assert s.clock_watch.suspect(NODE) and len(w) == 1 and not w[0].get("gate"), w
    assert len(_resyncs(net)) == 1


def test_a_node_with_a_stale_baseline_clears_on_a_fresh_burst_and_the_pushes_stop():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    s.clock_watch._node(NODE).base = [20_000] * 5       # a baseline taken at a stale level (a restore, a timed-out gate)
    for _ in range(3):
        _sample(s, net, clock, 0)
    assert s.clock_watch.suspect(NODE), "the right level looks like a step against a stale baseline"
    assert len(_resyncs(net)) == 1
    _burst(net, clock)                                   # it answers the push with a burst
    for _ in range(4):
        _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE), "two samples after the burst, 2 s apart, are its new level"
    n = len(_resyncs(net))
    for _ in range(20):
        _sample(s, net, clock, 0, dt_ms=1000)
    assert len(_resyncs(net)) == n and not s.clock_watch.suspect(NODE), "no more pushes"
    # CONTROL: a phone that ignores the push (no burst) stays suspect and is asked again
    s2, net2, clock2, ps2, info2 = go_live_wired(2, "ffa")
    _baseline(s2, net2, clock2)
    for _ in range(8):
        _sample(s2, net2, clock2, 60_000, dt_ms=2000)
    assert s2.clock_watch.suspect(NODE) and len(_resyncs(net2)) >= 1


def test_a_kill_in_the_confirmation_gap_is_re_scored_to_match_the_replay():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _sample(s, net, clock, 60_000)                       # the first shifted sample: not confirmed yet
    assert not s.clock_watch.suspect(NODE) and s.clock_watch.pending(NODE)
    clock["t"] += 500
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival + 60_000, seq=1)
    assert _kill_times(s) == [arrival], "F485: a fact dated 60 s ahead of its arrival is scored at arrival at once"
    _sample(s, net, clock, 60_000)                       # confirmed: the board is re-derived
    assert s.clock_watch.suspect(NODE)
    assert _kill_times(s) == [arrival], _kill_times(s)
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [k["t"] for k in sc.kills] == _kill_times(s), "the live board and a replay agree"


def test_a_pickup_in_the_confirmation_gap_books_the_right_spawn():
    for step in (-60_000, 60_000):
        s, clock = powerup_session()
        _wire_mono(s, clock)
        powerup_station(s, "u1", 5, "overshield")
        go = powerup_live(s, clock)
        clock.t = go + 70_000
        s.tick()
        _pu_burst(s, clock)
        _pu_phone_samples(s, clock, 0, n=5)
        _pu_phone_samples(s, clock, step, n=1)
        assert not s.clock_watch.suspect("phone-0") and s.clock_watch.pending("phone-0")
        clock.t = go + 121_000
        s.tick()
        powerup_pickup(s, clock, 5, seq=1, t=clock.t + step, next_spawn_in_s=59)
        assert len([line for line in powerup_feed(s) if "TOOK" in line]) == 1, (step, powerup_feed(s))
        assert s._station_view("u1")["item_available"] is False, f"step {step}: the gap take hit the wrong spawn"


def test_an_offline_fact_from_before_the_step_keeps_its_own_time_after_the_clear():
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k)
    since = 10_000
    assert w.sample("n", -60_000, since) == []
    assert w.sample("n", -60_000, since + 2_000) == ["suspect"]
    for k in range(1, 40):
        w.sample("n", -60_000, since + 2_000 + 2_000 * k)         # the step lasts about 80 s
    t0 = since + 2_000 + 2_000 * 40
    assert w.sample("n", 0, t0) == [] and w.sample("n", 0, t0 + 2_000) == ["cleared"]
    until = w.windows["n"][-1]["until"]
    pre_step = since - 7_000          # stamped before the last sample on the level (4 s), flushed after the clear
    assert w.stepped("n", pre_step, until + 5_000) is False, "genuine pre-step time keeps its own t"
    w2 = ClockWatch()
    for k in range(5):
        w2.sample("n", 0, 1000 * k)
    w2.sample("n", 60_000, since)
    assert w2.sample("n", 60_000, since + 2_000) == ["suspect"]
    w2.sample("n", 0, since + 10_000)
    assert w2.sample("n", 0, since + 12_000) == ["cleared"]
    inside = since + 5_000 + 60_000                               # stamped during the window (stepped copy), flushed late
    assert w2.stepped("n", inside, since + 20_000) is True
    # F705, accepted: with no seq, a flush stamped after the last sample on the level (4 s) cannot be placed before or
    # after the step, so it is ambiguous even when it was made before it
    assert w.verdict("n", since - 5_000, until + 5_000) == "ambiguous"


def _all_status(net, clock, n, step_by_node=None):
    """One heartbeat from each of `n` nodes, node `i` stamped `step_by_node[i]` ms ahead of MC."""
    for i in range(n):
        step = (step_by_node or {}).get(i, 0)
        net.simulate_status(f"node{i}", {"arm_state": "live", "synced": True}, clock["t"], t=clock["t"] + step)


def test_an_mc_wall_clock_step_re_baselines_every_node_and_suspects_nobody():
    s, net, clock, ps, info = go_live_wired(3, "ffa")
    for i in range(3):
        _burst(net, clock, nid=f"node{i}")
    for _ in range(5):
        clock["t"] += 2000
        _all_status(net, clock, 3)
    # MC's wall clock steps 20 s forward while its monotonic clock does not: every phone's drift falls by 20 s at once
    clock["t"] += 20_000
    s._mono_off["v"] += 20_000
    for _ in range(6):
        clock["t"] += 2000
        _all_status(net, clock, 3, step_by_node={0: -20_000, 1: -20_000, 2: -20_000})   # the phones' own clocks did not move
    for i in range(3):
        assert not s.clock_watch.suspect(f"node{i}") and not s.clock_watch.windows.get(f"node{i}")
        assert _resyncs(net, f"node{i}") == []
    # CONTROL: one phone stepping alone is still caught after the MC step
    for k in range(6):
        clock["t"] += 2000
        _all_status(net, clock, 3, step_by_node={0: 40_000, 1: -20_000, 2: -20_000})
    assert s.clock_watch.suspect("node0") and not s.clock_watch.suspect("node1")


def test_two_phones_stepping_together_are_both_suspected():
    s, net, clock, ps, info = go_live_wired(3, "ffa")
    for i in range(3):
        _burst(net, clock, nid=f"node{i}")
    for _ in range(5):
        clock["t"] += 2000
        _all_status(net, clock, 3)
    for _ in range(4):
        clock["t"] += 2000
        _all_status(net, clock, 3, step_by_node={0: 60_000, 1: 60_000})
    assert s.clock_watch.suspect("node0") and s.clock_watch.suspect("node1") and not s.clock_watch.suspect("node2")
    assert len(_resyncs(net, "node0")) == 1 and len(_resyncs(net, "node1")) == 1


def test_one_phone_stepping_in_a_two_player_match_is_suspected():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    for i in range(2):
        _burst(net, clock, nid=f"node{i}")
    for _ in range(5):
        clock["t"] += 2000
        _all_status(net, clock, 2)
    for _ in range(4):
        clock["t"] += 2000
        _all_status(net, clock, 2, step_by_node={1: -60_000})
    assert s.clock_watch.suspect("node1") and not s.clock_watch.suspect("node0")


def test_a_resync_burst_whose_replies_never_land_does_not_clear_at_the_stepped_level():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    for _ in range(3):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE) and len(_resyncs(net)) == 1
    _burst(net, clock, step_ms=60_000)               # it sends the burst, but no time_res lands: still on the stepped offset
    for _ in range(20):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE), "a stable stepped level is not a clear"
    _burst(net, clock, step_ms=0)                    # CONTROL: replies that land put it back near MC time
    for _ in range(4):
        _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE)


def test_the_real_netserver_marks_a_bind_so_a_relink_does_not_blind_the_clock_watch():
    from brx_mcp.mc.net import NetServer, NodeRecord
    net = NetServer()
    net._loop = object()
    seen = []
    net.on_node(lambda info: seen.append(info))
    net._on_bind(NodeRecord(node_id="n1", node_type="phone", app_ver="x"), {})
    assert seen and seen[-1].get("bind") is True, seen
    net._fire_node(NodeRecord(node_id="n1", node_type="phone", app_ver="x"))
    assert not seen[-1].get("bind"), "CONTROL: a hello is not a bind"


def _fact(net, clock, ps, info, kind, node, victim_i, killer_i, t, seq, **extra):
    net.simulate_event(node, {"type": kind, "t": t, "match_id": info["match_id"], "player_id": ps[victim_i]["player_id"],
                              "shooter_num": ps[killer_i]["player_num"], "shooter_team": 1, **extra}, clock["t"], seq=seq)


def _tdm_gap_session(frag=3):
    """4 players (0 and 2 red, 1 and 3 blue), cap `frag`. node3 is the one whose clock steps."""
    s, net, clock, ps, info = go_live_wired(4, "tdm", {"scoring": {"frag_limit": frag, "win_by": "kills"}})
    for i in range(4):
        _burst(net, clock, nid=f"node{i}")
    for _ in range(4):
        clock["t"] += 2000
        _all_status(net, clock, 4)
    return s, net, clock, ps, info


def _gap_open(net, clock, nid, step=60_000):
    clock["t"] += 500
    net.simulate_status(nid, {"arm_state": "live", "synced": True}, clock["t"], t=clock["t"] + step)
    clock["t"] += 500


def _confirm(net, clock, nid, step=60_000):
    for _ in range(2):
        clock["t"] += 2000
        net.simulate_status(nid, {"arm_state": "live", "synced": True}, clock["t"], t=clock["t"] + step)


def test_a_transient_cap_in_the_rescore_leaves_a_later_real_cap_able_to_end_the_match():
    s, net, clock, ps, info = _tdm_gap_session(frag=3)
    t0 = clock["t"]
    _fact(net, clock, ps, info, "death", "node1", 1, 0, t0 - 300, 1)         # red +1
    _fact(net, clock, ps, info, "death", "node1", 1, 0, t0 - 200, 2)         # red +1
    _fact(net, clock, ps, info, "death", "node2", 2, 0, t0 + 5_000, 3)       # a team kill stamped later: red -1
    _gap_open(net, clock, "node3")
    _fact(net, clock, ps, info, "death", "node3", 3, 0, clock["t"] + 60_000, 4)   # red +1, at the stepped time
    assert s.phase == "live" and scorer_of(s).team_scores()["red"] == 2
    _confirm(net, clock, "node3")     # re-scored: in `t` order the board passes 3 for a moment, then the team kill
    assert s.clock_watch.suspect("node3")
    assert s.phase == "live", "the transient cap is not a whistle"
    _fact(net, clock, ps, info, "death", "node1", 1, 0, clock["t"], 5)       # a real third kill
    assert s.phase != "live", "a later real cap still ends the match"


def test_a_rescore_that_genuinely_reaches_the_cap_ends_the_match():
    s, net, clock, ps, info = _tdm_gap_session(frag=3)
    t0 = clock["t"]
    _fact(net, clock, ps, info, "death", "node1", 1, 0, t0 - 300, 1)
    _gap_open(net, clock, "node3", step=-60_000)
    _fact(net, clock, ps, info, "death", "node3", 3, 0, clock["t"] - 60_000, 2)
    assert s.phase == "live" and scorer_of(s).team_scores()["red"] == 2
    # a stored fact the live scorer never took (a flush lost on the way): the replay finds the cap reached
    s.store.log("node1", "death", 77, clock["t"] - 100, clock["t"] - 100, info["match_id"], False,
                {"type": "death", "t": clock["t"] - 100, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                 "shooter_num": ps[0]["player_num"], "shooter_team": 1, "seq": 77})
    _confirm(net, clock, "node3", step=-60_000)
    assert s.phase != "live", "the re-scored board reached the cap, so the match ends as it would live"


def test_no_lead_alert_fires_again_after_a_rebuild():
    from brx_mcp.mc.types import FEEDBACK_MAX_AGE_MS
    s, net, clock, ps, info = go_live_wired(2, "ffa", {"scoring": {"frag_limit": 50, "win_by": "kills"}})
    alerts = []
    s._alert = lambda kind, scope, extra=None: alerts.append((kind, scope))   # every scorer MC builds calls this
    scorer_of(s).on_alert = s._alert
    for i in range(2):
        _burst(net, clock, nid=f"node{i}")
    _fact(net, clock, ps, info, "death", "node1", 1, 0, clock["t"], 1)       # player 0 takes the lead, once
    assert [a for a in alerts if a[0] == "lead_taken"] == [("lead_taken", ps[0]["player_id"])]
    clock["t"] += FEEDBACK_MAX_AGE_MS + 5_000                                  # the replay skips alerts for a fact this old
    for _ in range(4):
        clock["t"] += 2000
        _all_status(net, clock, 2)
    _gap_open(net, clock, "node1")
    _fact(net, clock, ps, info, "hit_taken", "node1", 1, 0, clock["t"] + 60_000, 2, dmg=9)   # a scoring fact in the gap
    _confirm(net, clock, "node1")
    assert s.clock_watch.suspect("node1")
    alerts.clear()
    _fact(net, clock, ps, info, "death", "node1", 1, 0, clock["t"], 3)       # the leader leads on: nothing to announce
    assert [a for a in alerts if a[0] in ("lead_taken", "lead_lost")] == [], alerts


def test_a_confirmation_with_no_scoring_fact_in_the_gap_does_not_rebuild_the_scorer():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    before = scorer_of(s)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE) and scorer_of(s) is before, "nothing to re-date: the same scorer stays"


# --------------------------------------------------------------------------- polish round 3
def test_an_mc_step_back_leaves_a_suspect_node_suspect_and_able_to_clear():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE)
    clock["t"] -= 5_000                 # MC's wall clock steps back 5 s; its monotonic clock does not
    s._mono_off["v"] -= 5_000
    _sample(s, net, clock, 65_000, dt_ms=500)       # the phone's drift now reads 5 s more
    assert s.clock_watch.suspect(NODE)
    clock["t"] += 500
    _death_at(net, clock, ps, info, clock["t"] + 65_000, seq=1)
    assert _kill_times(s)[-1] == clock["t"], "still scored at arrival: the window moved with MC's clock"
    # the phone puts its clock right: in MC's new frame its drift is +5 s, which is its old level (0) moved by the step
    for _ in range(3):
        _sample(s, net, clock, 5_000)
    assert not s.clock_watch.suspect(NODE), "it can still clear against the moved reference"


def test_the_whistle_of_a_rescore_is_the_crossing_that_still_stands():
    s, net, clock, ps, info = _tdm_gap_session(frag=3)
    t0 = clock["t"]
    _fact(net, clock, ps, info, "death", "node1", 1, 0, t0 - 300, 1)         # red +1
    _fact(net, clock, ps, info, "death", "node1", 1, 0, t0 - 250, 2)         # red +1
    _fact(net, clock, ps, info, "death", "node2", 2, 0, t0 + 5_000, 3)       # a team kill: red -1
    _gap_open(net, clock, "node3", step=-60_000)
    _fact(net, clock, ps, info, "death", "node3", 3, 0, clock["t"] - 60_000, 4)   # red +1 (re-dated to arrival)
    assert s.phase == "live" and scorer_of(s).team_scores()["red"] == 2
    last = t0 + 6_000
    s.store.log("node1", "death", 77, last, last, info["match_id"], False,       # red +1 again, after the team kill
                {"type": "death", "t": last, "match_id": info["match_id"], "player_id": ps[1]["player_id"],
                 "shooter_num": ps[0]["player_num"], "shooter_team": 1, "seq": 77})
    _confirm(net, clock, "node3", step=-60_000)     # in `t` order: 3 (cap), 2 (team kill), 3 again at `last`
    assert s.phase != "live"
    assert scorer_of(s).end_t == last, (scorer_of(s).end_t, last)


def test_a_session_with_a_wall_clock_and_no_monotonic_one_sees_no_false_mc_step():
    s, net, clock, ps, info = _go_live(2, "ffa")          # not wired: the default monotonic clock
    assert s.mono_ms() == s.now_ms()
    _burst(net, clock)
    for _ in range(3):
        _sample(s, net, clock, 0)
    clock["t"] += 20_000                                  # a test jumps the wall clock
    assert s.clock_watch.note_clock(s.now_ms(), s.mono_ms()) is False


# --------------------------------------------------------------------------- follow-up: replay frame, short back-step window
def test_a_fact_scored_live_before_an_mc_step_is_replayed_the_same_after_it():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    assert s.clock_watch.suspect(NODE)
    clock["t"] += 1_000
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival + 60_000, seq=1)          # scored live at its arrival, inside the window
    assert _kill_times(s) == [arrival]
    # MC's wall clock steps 5 s forward: the window moves into the new frame, and the stored arrival does not
    clock["t"] += 5_000
    s._mono_off["v"] += 5_000
    _sample(s, net, clock, 55_000, dt_ms=500)
    assert s.clock_watch.suspect(NODE)
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [k["t"] for k in sc.kills] == _kill_times(s), "the stored verdict, not the moved window, decides the replay"


def _mock_trips(node, true_off, n, rtt_ms=20):
    """Feed `n` round trips to a MockNode: the server clock reads `true_off` ms ahead of the node's wall clock.
    Returns the offset after each one."""
    import time
    seen = []
    for _ in range(n):
        t_node = time.time() * 1000 - rtt_ms
        node._take_time_res({"t_node": t_node, "server_t": t_node + rtt_ms / 2 + true_off})
        seen.append(node.offset_ms)
    return seen


def _synced_mock(name, off=100):
    from brx_mcp.mc.mock_node import MockNode
    node = MockNode("ws://example.invalid/ws", node_id=name)
    _mock_trips(node, off, 8)
    return node


def test_f477_mock_outlier_filter_uses_clock_js_median_for_an_even_count():
    """Round 2 (Codex): clock.js `_median` averages the two middle RTTs for an even count. With 10, 10, 30, 30 the median
    is 20, so a 70 ms reply is an outlier on the phone; the upper-middle median (30) would let it through."""
    from brx_mcp.mc.mock_node import MockNode
    node = MockNode("ws://example.invalid/ws", node_id="f477med")
    for r in (10, 10, 30, 30):
        _mock_trips(node, 100, 1, rtt_ms=r)
    n = node._samples
    _mock_trips(node, 100, 1, rtt_ms=70)
    assert node._samples == n, "a 70 ms reply over 3x the 20 ms median is rejected, as on the phone"


def test_f477_mock_reconnect_burst_snaps_a_step_made_while_offline():
    """F477, mirrored in the MockNode (as clock.js `newBurst` does): the burst is EWMA-averaged sample by sample, and the
    fifth snaps to the burst's best sample when it differs from the PRE-burst offset by more than CLOCK_STEP_MS."""
    node = _synced_mock("f477")
    node._start_reconnect_burst()
    seen = _mock_trips(node, 100 + 60_000, 5)
    for i in range(4):      # intermediate offsets are the EWMA, not a replacement
        want = 100 + 60_000 * (1 - 0.8 ** (i + 1))
        assert abs(seen[i] - want) < 5, (i, seen)
    assert abs(seen[4] - 60_100) < 5, seen


def test_f477_mock_step_is_measured_against_the_pre_burst_offset():
    """A 4 s step: the EWMA has closed about 67% of it by the fifth sample, so a compare against the CURRENT offset
    would see about 1.3 s and not snap."""
    node = _synced_mock("f477c")
    node._start_reconnect_burst()
    seen = _mock_trips(node, 100 + 4_000, 5)
    assert abs(seen[4] - 4_100) < 5, seen


def test_f477_mock_one_second_difference_stays_on_the_ewma():
    node = _synced_mock("f477b")
    node._start_reconnect_burst()
    seen = _mock_trips(node, 1_100, 5)
    assert abs(seen[4] - (100 + 1000 * (1 - 0.8 ** 5))) < 5, seen


def test_f477_mock_a_rejected_reply_is_not_counted_and_the_burst_best_is_min_rtt():
    node = _synced_mock("f477d")
    node._start_reconnect_burst()
    _mock_trips(node, 60_100, 3)
    _mock_trips(node, 60_100, 1, rtt_ms=500)         # over 3x the median: rejected
    assert node._recon["n"] == 2, node._recon
    _mock_trips(node, 60_100, 1)
    _mock_trips(node, 60_100 + 4_000, 1, rtt_ms=55)  # slow and skewed, LAST: not the best
    assert abs(node.offset_ms - 60_100) < 5, node.offset_ms


def test_f477_mock_reconnect_keeps_a_pending_forced_burst_and_a_part_synced_node_owes_only_the_rest():
    node = _synced_mock("f477e")
    node._forced = 3
    node._start_reconnect_burst()
    assert node._forced == 3
    from brx_mcp.mc.mock_node import MockNode
    part = MockNode("ws://example.invalid/ws", node_id="f477f")
    _mock_trips(part, 100, 2)
    part._start_reconnect_burst()
    assert part._recon is None and part._samples == 2
    _mock_trips(part, 5_000, 3)                      # the rest of the first burst: replaces the offset outright
    assert abs(part.offset_ms - 5_000) < 5, part.offset_ms


def test_f477_mock_welcome_seed_applies_only_before_any_round_trip():
    from brx_mcp.mc.mock_node import MockNode
    import time
    node = _synced_mock("f477g")
    held = node.offset_ms
    node._apply_welcome({"server_t": time.time() * 1000 + 60_000})
    assert node.offset_ms == held
    fresh = MockNode("ws://example.invalid/ws", node_id="f477h")
    fresh._apply_welcome({"server_t": time.time() * 1000 + 60_000})
    assert abs(fresh.offset_ms - 60_000) < 50



def test_the_gap_rescore_stamps_its_verdict_so_a_later_replay_agrees():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _sample(s, net, clock, 60_000)
    clock["t"] += 500
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival + 60_000, seq=1)          # in the confirmation gap
    _sample(s, net, clock, 60_000)                                    # confirmed: re-scored and stamped
    assert _kill_times(s) == [arrival]
    clock["t"] += 5_000
    s._mono_off["v"] += 5_000
    _sample(s, net, clock, 55_000, dt_ms=500)
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [k["t"] for k in sc.kills] == [arrival]


def test_a_fact_queued_offline_through_a_short_backward_step_is_read_as_stepped_after_the_window():
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k, seq_hi=10)
    since = 10_000
    w.sample("n", -60_000, since, seq_hi=10)
    assert w.sample("n", -60_000, since + 2_000, seq_hi=11) == ["suspect"]
    w.sample("n", 0, since + 30_000)
    assert w.sample("n", 0, since + 32_000) == ["cleared"]            # the window lasted 30 s: shorter than the 60 s step
    until = w.windows["n"][-1]["until"]
    queued = since + 10_000 - 60_000                                  # stamped in the window by the stepped clock
    assert w.stepped("n", queued, until + 5_000, seq=12) is True, "queued after the step began: its t is 60 s early"
    genuine = since - 45_000                                          # stamped before the step; the same time band
    assert w.stepped("n", genuine, until + 5_000, seq=8) is False, "CONTROL: it was sent before the window opened"
    assert w.stepped("n", genuine, until + 5_000) is False, "no seq: the older reading stands"


# --------------------------------------------------------------------------- follow-up polish round 1
def _short_back_step_watch(seq_at_first_shifted=9):
    """A node steps back 60 s for a 30 s window. `seq_at_first_shifted` is the highest seq MC had received just before
    the first shifted sample."""
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k, seq_hi=7)
    since = 10_000
    w.sample("n", -60_000, since, seq_hi=seq_at_first_shifted)
    assert w.sample("n", -60_000, since + 2_000, seq_hi=seq_at_first_shifted + 1) == ["suspect"]
    w.sample("n", 0, since + 30_000)
    assert w.sample("n", 0, since + 32_000) == ["cleared"]
    return w, since, w.windows["n"][-1]["until"]


def test_an_offline_pre_step_fact_keeps_its_t_and_a_post_step_one_is_stepped():
    # MC had seq 7 at the last sample on the level and seq 9 at the first shifted one. Fact 6 was made before the step
    # and is still queued; fact 10 was made after the step and is queued too.
    w, since, until = _short_back_step_watch(seq_at_first_shifted=9)
    in_band = since - 45_000
    assert w.stepped("n", in_band, until + 5_000, seq=6) is False, "below a seq MC had on the level: older than the step"
    assert w.stepped("n", since + 5_000 - 60_000, until + 5_000, seq=10) is True, "above it: made after the step"


def test_f705_a_seq_between_the_last_level_sample_and_the_first_shifted_one_is_not_trusted():
    # Fact 8 fills a hole after the window closed. MC had seq 9 at the first shifted sample, so the old anchor (9)
    # trusted 8, but 8 can have been made after the step: the step falls anywhere after the last sample on the level.
    w, since, until = _short_back_step_watch(seq_at_first_shifted=9)
    assert w.windows["n"][-1]["seq"] == 7, "the anchor is MC's seq_hi at the last sample on the level"
    assert w.verdict("n", since - 45_000, until + 5_000, seq=8) == "ambiguous"
    assert w.verdict("n", since - 45_000, until + 5_000, seq=7) is None, "CONTROL: MC already held seq 7 on the level"


def test_f705_a_live_fact_on_the_old_level_before_the_first_shifted_status_keeps_its_time():
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k)
    w.sample("n", -20_000, 6_000)
    assert w.sample("n", -20_000, 8_000) == ["suspect"]
    assert w.verdict("n", 5_000 - 150, 5_000) is None, "made before the step: its drift is still the old level"
    assert w.verdict("n", 5_000 - 20_000, 5_000) == "stepped", "made after it"
    assert w.verdict("n", 7_000 - 150, 7_000) == "stepped", "after the first shifted sample the window holds as before"


def test_f705_a_split_check_after_a_gate_opens_at_the_gate_s_own_sample():
    w = ClockWatch()
    for k in range(5):
        w.sample("n", 0, 1000 * k, seq_hi=3)
    w.connect("n", 10_000)
    t = 10_000
    for _ in range(5):
        w.sample("n", 0, t, kind="time_req")
        t += 20
    t += 1200
    gate = t
    w.sample("n", 0, gate, seq_hi=5)                  # the gate's own sample, on the level
    edges = [w.sample("n", d, gate + 1_000 * k, seq_hi=6) for k, d in ((1, -20_000), (2, -20_000), (3, -25_000))]
    assert edges[-1] == ["suspect"], edges
    assert (w.windows["n"][-1]["since"], w.windows["n"][-1]["seq"]) == (gate, 5)


def test_f705_a_pickup_before_the_first_shifted_status_books_the_right_spawn():
    for step in (-60_000, 0):
        s, clock = powerup_session()
        _wire_mono(s, clock)
        powerup_station(s, "u1", 5, "overshield")
        go = powerup_live(s, clock)
        clock.t = go + 70_000
        s.tick()
        _pu_burst(s, clock)
        _pu_phone_samples(s, clock, 0, n=5)
        clock.t = go + 121_000
        s.tick()
        powerup_pickup(s, clock, 5, seq=1, t=clock.t + step, next_spawn_in_s=59)
        assert len([line for line in powerup_feed(s) if "TOOK" in line]) == 1, (step, powerup_feed(s))
        assert s._station_view("u1")["item_available"] is False, f"step {step}: the take hit the wrong spawn"


def test_f705_a_fact_received_just_before_the_first_shifted_status_is_re_scored():
    # A backward step of 20 s: the kill made just after it reaches MC before the first shifted status. F485 sees
    # forward steps only, so before F705 nothing moved it off its stepped time.
    for step in (-20_000, 0):
        s, net, clock, ps, info = go_live_wired(2, "ffa")
        _baseline(s, net, clock)
        clock["t"] += 500
        arrival = clock["t"]
        _death_at(net, clock, ps, info, arrival + step, seq=1)
        assert _kill_times(s) == [arrival + step], "judged before any sample saw the step"
        _sample(s, net, clock, step, dt_ms=1500)
        _sample(s, net, clock, step)
        if step == 0:
            assert not s.clock_watch.suspect(NODE) and _kill_times(s) == [arrival], "CONTROL: a steady phone keeps its t"
            continue
        assert s.clock_watch.suspect(NODE)
        assert _kill_times(s) == [arrival], _kill_times(s)
        sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
        assert [k["t"] for k in sc.kills] == [arrival], "the live board and a replay agree"


def test_the_seq_anchor_survives_an_mcrestart_session():
    w, since, until = _short_back_step_watch()
    w2 = ClockWatch()
    w2.restore(w.to_snapshot())
    assert w2.windows == w.windows
    assert w2.stepped("n", since - 45_000, until + 5_000, seq=6) is False
    assert w2.stepped("n", since + 5_000 - 60_000, until + 5_000, seq=10) is True


def test_a_seq_reset_inside_a_window_fails_safe():
    w, since, until = _short_back_step_watch()
    in_band = since - 45_000
    assert w.stepped("n", in_band, until + 5_000, seq=3) is False, "CONTROL: without a reset a low seq is an old fact"
    w.drop_seq("n")                   # the phone reset its storage: its seq counter starts again from 1
    assert w.stepped("n", in_band, until + 5_000, seq=3) is True, "a low seq no longer proves anything"
    assert w.stepped("n", in_band, until + 5_000) is True
    w2 = ClockWatch()
    w2.restore(w.to_snapshot())
    assert w2.stepped("n", in_band, until + 5_000, seq=3) is True, "the reset is saved with the window"


def test_a_failing_restamp_does_not_escape_the_status_handler():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _sample(s, net, clock, 60_000)
    clock["t"] += 500
    _death_at(net, clock, ps, info, clock["t"] + 60_000, seq=1)

    def boom(*a, **k):
        raise RuntimeError("disk full")
    s.store.restamp_many = s.store.restamp = boom
    _sample(s, net, clock, 60_000)                       # confirms: the rescore's stamps fail, nothing raises
    assert s.clock_watch.suspect(NODE)


def test_a_confirmation_saves_the_session_snapshot_with_the_window():
    s, net, clock, ps, info = persisting_live()
    _wire_mono(s, clock)
    _baseline(s, net, clock)
    s._persist_last = 0.0
    saved = []
    real = s._persist
    s._persist = lambda: (saved.append(1), real())[1]
    _sample(s, net, clock, 60_000)
    n = len(saved)
    _sample(s, net, clock, 60_000)
    assert len(saved) > n, "the suspect edge persists the snapshot"
    import json
    assert json.loads(s._persist_path.read_text())["match"]["clock_suspect"][NODE]


def test_the_replay_order_reads_the_stored_verdict_not_a_recomputation():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    for _ in range(2):
        _sample(s, net, clock, 60_000)
    clock["t"] += 1_000
    a = clock["t"]
    _death_at(net, clock, ps, info, a + 60_000, seq=1)                 # node0 dies: stepped, scored at arrival `a`
    clock["t"] += 500
    net.simulate_event("node1", {"type": "death", "t": clock["t"], "match_id": info["match_id"],
                                 "player_id": ps[1]["player_id"], "shooter_num": ps[0]["player_num"],
                                 "shooter_team": 1}, clock["t"], seq=2)   # node1 dies 500 ms later, steady clock
    live = [(k["killer"], k["victim"]) for k in scorer_of(s).kills]
    assert live[0][1] == ps[0]["player_id"] and live[1][1] == ps[1]["player_id"]
    clock["t"] += 5_000                                                # MC steps forward: the window moves past `a`
    s._mono_off["v"] += 5_000
    _sample(s, net, clock, 55_000, dt_ms=500)
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [(k["killer"], k["victim"]) for k in sc.kills] == live, "node0's death still sorts first"


def test_a_hello_that_resets_the_seq_counter_reaches_the_clock_watch_once():
    from brx_mcp.mc.net import NetServer, NodeRecord
    net = NetServer()
    seen = []
    net.on_node(lambda info: seen.append(info))
    rec = NodeRecord(node_id="n1", node_type="phone", app_ver="x")
    rec.seq_reset = True
    net._fire_node(rec)
    net._fire_node(rec)
    assert seen[0].get("seq_reset") is True and not seen[1].get("seq_reset"), seen


# --------------------------------------------------------------------------- follow-up polish round 2
class _Capture:
    def __enter__(self):
        import logging
        self.lines = []
        outer = self

        class H(logging.Handler):
            def emit(self, record):
                outer.lines.append(record.getMessage())
        self.h, self.log = H(level=logging.DEBUG), logging.getLogger("brx.mc")
        self.old = self.log.level
        self.log.setLevel(logging.DEBUG)
        self.log.addHandler(self.h)
        return self

    def __exit__(self, *a):
        self.log.removeHandler(self.h)
        self.log.setLevel(self.old)


def test_the_watch_tells_an_ambiguous_late_flush_from_a_clean_stepped_fact():
    w, since, until = _short_back_step_watch(seq_at_first_shifted=9)
    assert w.verdict("n", since + 5_000, since + 5_000) == "stepped", "it arrived while the node was suspect"
    assert w.verdict("n", since + 5_000 - 60_000, until + 5_000, seq=10) == "ambiguous", "a late flush made after the anchor"
    assert w.verdict("n", since - 45_000, until + 5_000, seq=6) is None
    assert w.stepped("n", since + 5_000 - 60_000, until + 5_000, seq=10) is True


def _pu_stepped_window(s, clock, go):
    """phone-0 steps back 60 s for a short window, then is right again. MC had received seq 9 before the first shifted sample."""
    s.net.nodes["phone-0"].seq_hi = 9    # MC had applied seq 9 from this node
    _pu_burst(s, clock)
    _pu_phone_samples(s, clock, 0, n=5)
    _pu_phone_samples(s, clock, -60_000, n=4)
    assert s.clock_watch.suspect("phone-0")
    _pu_phone_samples(s, clock, 0, n=3)
    assert not s.clock_watch.suspect("phone-0")


def test_an_ambiguous_offline_pickup_takes_nothing_and_the_station_report_still_records_the_take():
    s, clock = powerup_session()
    _wire_mono(s, clock)
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 70_000
    s.tick()
    _pu_stepped_window(s, clock, go)
    clock.t = go + 121_000
    s.tick()                                              # spawn 2 is on the shelf
    p = s.players[s.node_player["phone-0"]]
    ev = {"type": "pickup", "t": clock.t - 90_000, "match_id": head_of(s)["match_id"], "node_id": "phone-0",
          "player_id": p["player_id"], "station_id": 5, "item_kind": "overshield", "seq": 11, "next_spawn_in_s": 59}
    with _Capture() as cap:
        s.ingest_batch("phone-0", [ev], clock.t)           # queued offline through the step, flushed late
    assert [x for x in powerup_feed(s) if "TOOK" in x] == [], "an ambiguous fact books no take"
    assert s._station_view("u1")["item_available"] is True
    assert len([x for x in cap.lines if "ambiguous" in x]) == 1, cap.lines
    powerup_action(s, clock, "u1", 5, "taken", player_num=p["player_num"])
    assert len([x for x in powerup_feed(s) if "TOOK" in x]) == 1 and s._station_view("u1")["item_available"] is False


def test_an_ambiguous_pickup_stamped_ahead_of_arrival_is_judged_on_its_own_time_not_the_clamp():
    """Round 3 (Codex): a pickup queued during a FORWARD step carries a `t` ahead of its arrival. The take path clamps `t`
    to `t_recv`; the verdict must read the fact's own time first, or the clamp hides the stepped band."""
    s, clock = powerup_session()
    _wire_mono(s, clock)
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 70_000
    s.tick()
    s.net.nodes["phone-0"].seq_hi = 9    # MC had applied seq 9 from this node
    _pu_burst(s, clock)
    _pu_phone_samples(s, clock, 0, n=5)
    _pu_phone_samples(s, clock, 60_000, n=4)
    assert s.clock_watch.suspect("phone-0")
    _pu_phone_samples(s, clock, 0, n=3)
    assert not s.clock_watch.suspect("phone-0")
    clock.t = go + 121_000
    s.tick()
    p = s.players[s.node_player["phone-0"]]
    ev = {"type": "pickup", "t": clock.t + 30_000, "match_id": head_of(s)["match_id"], "node_id": "phone-0",
          "player_id": p["player_id"], "station_id": 5, "item_kind": "overshield", "seq": 11, "next_spawn_in_s": 59}
    w = s.clock_watch.windows["phone-0"][-1]
    lo, hi = w["since"] + w["ref"] + w["shift"], w["until"] + w["ref"] + w["shift"]
    assert lo <= ev["t"] <= hi, ("control: the fact's own time is in the stepped band", lo, ev["t"], hi)
    assert s.clock_watch.verdict("phone-0", ev["t"], clock.t, 11) == "ambiguous", "control: on its own time it is ambiguous"
    s.ingest_batch("phone-0", [ev], clock.t)
    assert [x for x in powerup_feed(s) if "TOOK" in x] == [], "the clamp to t_recv must not hide the ambiguous verdict"


def test_an_ambiguous_kill_is_still_scored_at_arrival_and_logged_once():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    net.nodes[NODE].seq_hi = 9
    _baseline(s, net, clock)
    for _ in range(4):
        _sample(s, net, clock, -60_000)
    for _ in range(3):
        _sample(s, net, clock, 0)
    assert not s.clock_watch.suspect(NODE)
    w = s.clock_watch.windows[NODE][-1]
    clock["t"] += 500
    t = w["since"] + 5_000 - 60_000
    with _Capture() as cap:
        net.simulate_event(NODE, {"type": "death", "t": t, "match_id": info["match_id"], "player_id": ps[0]["player_id"],
                                  "shooter_num": ps[1]["player_num"], "shooter_team": 1, "seq": 11}, clock["t"])
    assert _kill_times(s)[-1] == clock["t"]
    assert len([x for x in cap.lines if "ambiguous" in x]) == 1, cap.lines


def test_a_fresh_process_hello_drops_a_restored_anchor():
    from brx_mcp.mc.net import NetServer, NodeRecord
    from brx_mcp.mc.compile import Compiler
    from brx_mcp.mc.fakes import FakeArmory, demo_armory
    from brx_mcp.mc.state import Session
    w, since, until = _short_back_step_watch()
    net = NetServer()
    s = Session(Compiler(), net, FakeArmory(demo_armory()))
    s.clock_watch.restore(w.to_snapshot())
    assert s.clock_watch.windows["n"][-1]["seq"] == 7
    seen = []
    net.on_node(lambda info: seen.append(info))
    rec = NodeRecord(node_id="n", node_type="phone", app_ver="x")      # this process has never heard of it: seq_hi is 0
    net._fire_node(rec)
    assert s.clock_watch.windows["n"][-1]["seq"] is None and s.clock_watch.windows["n"][-1].get("reset") is True
    # CONTROL: a node this process has already heard facts from keeps its anchor
    s.clock_watch.restore(w.to_snapshot())
    heard = NodeRecord(node_id="n", node_type="phone", app_ver="x")
    heard.seq_hi = 12
    net._fire_node(heard)
    assert s.clock_watch.windows["n"][-1]["seq"] == 7


def test_a_hello_with_a_seq_next_below_seq_hi_drops_the_anchor_end_to_end():
    from _skip import Skipped
    try:
        import websockets  # noqa: F401
    except ImportError:
        raise Skipped("websockets")
    import asyncio
    from _net_harness import NetHarness as _Harness, net_until as _until, run_net as _run
    from brx_mcp.mc.compile import Compiler
    from brx_mcp.mc.fakes import FakeArmory, demo_armory
    from brx_mcp.mc.mock_node import MockNode
    from brx_mcp.mc.state import Session

    async def go():
        async with _Harness() as h:
            s = Session(Compiler(), h.net, FakeArmory(demo_armory()))
            w, since, until = _short_back_step_watch()
            s.clock_watch.restore({"n1": w.to_snapshot()["n"]})
            node = MockNode(h.url, node_id="n1", gun_name="GUN-A", gun_tail="3D4F", heartbeat_ms=100)
            await node.start()
            await node.wait_connected()
            for _ in range(3):
                node.emit({"type": "respawn", "match_id": "m"})
            assert await _until(lambda: h.net.nodes["n1"].seq_hi >= 3)
            s.clock_watch.restore({"n1": w.to_snapshot()["n"]})            # the anchor is back after the first hello
            await node.disconnect()
            node.seq_next = 1                                              # storage reset: the counter starts over
            node.reconnect()
            assert await _until(lambda: (s.clock_watch.windows["n1"][-1].get("reset") is True))
            await node.close()
    _run(go())


# F485: a fact dated AHEAD of its own arrival by more than CLOCK_STEP_MS cannot be genuine, so it is scored at arrival
# at once, even before the watch has confirmed the step.

def _f485(nsamples):
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    end = scorer_of(s).end_t
    clock["t"] = end - 25_000
    s.tick()
    for _ in range(nsamples):
        _sample(s, net, clock, 60_000, dt_ms=2000)
    clock["t"] += 500
    _death_at(net, clock, ps, info, end + 30_000, seq=1)     # 60 s ahead of its arrival, past the end
    return s, net, clock, ps, info


def test_a_death_dated_after_the_end_by_a_forward_step_scores_at_arrival_before_the_step_is_confirmed():
    for n in (0, 1, 2):
        s, net, clock, ps, info = _f485(n)
        assert len(scorer_of(s).kills) == 1 and len(scorer_of(s).post_end) == 0, f"{n} samples"
        assert _kill_times(s) == [clock["t"]], f"{n} samples"


def test_a_future_dated_fact_replays_to_the_same_board():
    for n in (0, 1):
        s, net, clock, ps, info = _f485(n)
        facts = s._match_facts(info["match_id"])
        assert any(f.get("body", f).get("_stepped") is True for f in facts if "death" in str(f))
        sc = s._replay(scorer_of(s), facts)
        assert [k["t"] for k in sc.kills] == _kill_times(s) and len(sc.post_end) == 0
        s.clock_watch.clear_all()          # nothing but the stored verdict can say it was stepped
        sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
        assert [k["t"] for k in sc.kills] == _kill_times(s)


def test_a_fact_a_little_ahead_of_its_arrival_keeps_its_own_time():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    clock["t"] += 500
    t = clock["t"] + CLOCK_STEP_MS - 1000
    _death_at(net, clock, ps, info, t, seq=1)
    assert _kill_times(s) == [t]


def test_an_mc_step_back_does_not_make_a_genuine_fact_future_dated():
    for sample_first in (True, False):
        s, net, clock, ps, info = go_live_wired(2, "ffa")
        _baseline(s, net, clock)
        clock["t"] += 1_000
        s.clock_watch.note_clock(clock["t"], s.mono_ms())
        clock["t"] -= 5_000               # MC's wall clock steps back 5 s; the phone's own time did not
        s._mono_off["v"] -= 5_000
        if sample_first:
            _sample(s, net, clock, 5_000, dt_ms=500)
        t = clock["t"] + 5_000 + 200
        _death_at(net, clock, ps, info, t, seq=1)
        assert _kill_times(s) == [t], f"sample_first={sample_first}"


def _watch_at(level, n=5):
    w = ClockWatch()
    for k in range(n):
        assert w.sample("n", level, 1000 * k) == []
    return w


def test_the_future_rule_is_absolute_for_a_slow_uplink_and_widened_for_a_positive_baseline():
    # a node whose statuses arrive 5 s late (median -5 s): a fact 0.5 s late is genuine, not "8.5 s ahead of the level"
    w = _watch_at(-5_000)
    assert w.verdict("n", 20_000 - 500, 20_000) is None
    assert w.verdict("n", 20_000 + 2_000, 20_000) is None            # under the threshold
    assert w.verdict("n", 20_000 + CLOCK_STEP_MS + 1, 20_000) == "stepped"
    # a node whose baseline is +2 s: the threshold widens by it
    w = _watch_at(2_000)
    assert w.verdict("n", 20_000 + 4_000, 20_000) is None
    assert w.verdict("n", 20_000 + 6_000, 20_000) == "stepped"


def test_the_future_rule_holds_without_a_baseline_and_rests_briefly_after_an_mc_step():
    w = ClockWatch()                                               # a fresh process: no baseline at all
    assert w.verdict("n", 20_000 + 60_000, 20_000) == "stepped"
    assert w.verdict("n", 20_000 + 2_000, 20_000) is None
    w = ClockWatch()
    assert not w.note_clock(1_000, 1_000)
    assert w.note_clock(2_000, 7_000)                                 # MC's wall clock stepped back 5 s
    assert w.verdict("n", 2_500 + 5_200, 2_500) is None               # every genuine t now leads t_recv by the step
    assert w.verdict("n", 2_000 + MC_STEP_QUIET_MS + 1_000 + 60_000, 2_000 + MC_STEP_QUIET_MS + 1_000) == "stepped"


def test_a_forward_stepped_death_after_an_mc_restart_scores_before_any_sample():
    s, net, clock, ps, info = persisting_live()
    _wire_mono(s, clock)
    _baseline(s, net, clock)
    clock["t"] += 3000
    s2, net2 = restart_session(s, clock)
    _wire_mono(s2, clock)
    assert s2.resume_match() == "live"
    from brx_mcp.mc.fakes import demo_armory
    for i in range(2):
        net2.simulate_hello(f"node{i}", f"GUN-{chr(65 + i)}-{demo_armory()[i]['ble']['tail']}")
    clock["t"] += 500
    assert s2.clock_watch.suspect(NODE) is False
    s2.net.simulate_event(NODE, {"type": "death", "t": clock["t"] + 60_000, "match_id": info["match_id"],
                                 "player_id": ps[0]["player_id"], "shooter_num": ps[1]["player_num"],
                                 "shooter_team": 1}, clock["t"], seq=9)
    assert _kill_times(s2)[-1] == clock["t"]


def test_an_mc_step_back_then_a_fact_before_any_sample_keeps_its_own_time():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    clock["t"] += 1_000
    s._note_mc_clock()                             # MC has read its clock before (every status does)
    clock["t"] -= 5_000
    s._mono_off["v"] -= 5_000                      # MC stepped; no status has arrived since, and none ever set a baseline
    t = clock["t"] + 5_000 + 200
    _death_at(net, clock, ps, info, t, seq=1)
    assert _kill_times(s) == [t]


def test_a_pickup_after_an_mc_step_back_is_still_taken_once():
    """F485: a pickup that is the first thing to arrive after MC's own clock stepped back sees that step first
    (`_note_mc_clock()` on the pickup path), so its genuine lead is not read as a phone step."""
    s, clock = powerup_session()
    _wire_mono(s, clock)
    powerup_station(s, "u1", 5, "overshield")
    go = powerup_live(s, clock)
    clock.t = go + 70_000
    s.tick()
    _pu_burst(s, clock)
    _pu_phone_samples(s, clock, 0, n=5)
    clock.t = go + 126_000
    s.tick()
    clock.t -= 5_000
    s._mono_off["v"] -= 5_000
    powerup_pickup(s, clock, 5, seq=1, t=clock.t + 5_200, next_spawn_in_s=59)
    assert len([line for line in powerup_feed(s) if "TOOK" in line]) == 1
    assert s.clock_watch.verdict("phone-0", clock.t + 5_200, clock.t, 1) is None, "the pickup saw MC's step: quiet period"
    assert not s.clock_watch.suspect("phone-0")


def test_a_gap_fact_that_the_future_rule_misses_is_still_rescored_when_the_step_is_confirmed():
    """The +60 s gap is caught at once now (a fact 60 s ahead). What still reaches the rescore is a step whose fact is
    NOT ahead of its arrival by more than CLOCK_STEP_MS: a slow-uplink node (baseline -5 s) that steps +6 s."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _burst(net, clock)
    for i in range(5):
        _sample(s, net, clock, -5_000, kind="time_req" if i % 2 else "status")
    _sample(s, net, clock, 1_000)                       # drift +1 s: 6 s above the level, unconfirmed
    assert s.clock_watch.pending(NODE)
    clock["t"] += 500
    arrival = clock["t"]
    _death_at(net, clock, ps, info, arrival + 1_000, seq=1)
    assert _kill_times(s) == [arrival + 1_000], "not future-dated enough: it is taken at its own time for now"
    _sample(s, net, clock, 1_000)                       # confirmed: re-scored to arrival
    assert s.clock_watch.suspect(NODE)
    assert _kill_times(s) == [arrival]
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert [k["t"] for k in sc.kills] == _kill_times(s)


def test_f477_mock_asks_for_a_replacement_time_req_per_rejected_reply_at_most_five_times():
    """transport.js: a reply rejected as an RTT outlier is replaced by a new time_req during a reconnect burst, at most
    five times, and never once the burst is over."""
    import time
    node = _synced_mock("f477i")
    sent = []
    node._send = sent.append
    node._start_reconnect_burst()

    def slow():
        node._handle({"kind": "time_res", "body": {"t_node": time.time() * 1000 - 900, "server_t": 0}})

    for _ in range(7):
        slow()
    assert len(sent) == 5, len(sent)
    assert all(e["kind"] == "time_req" for e in sent)
    node._recon = None
    slow()
    assert len(sent) == 5, "no replacement once the burst is done"


# --------------------------------------------------------------------------- F476: the connect gate (deferred check)
def _reconnect(s, net, clock):
    from brx_mcp.mc.fakes import demo_armory
    net.simulate_hello(NODE, f"GUN-A-{demo_armory()[0]['ble']['tail']}")


def _batch_death(s, clock, ps, info, t, seq):
    ev = {"type": "death", "t": t, "seq": seq, "match_id": info["match_id"], "player_id": ps[0]["player_id"],
          "shooter_num": ps[1]["player_num"], "shooter_team": 1}
    s.ingest_batch(NODE, [ev], clock["t"])


def _gate_run(level, live_t_off, batch_t_off=-5_000):
    """A phone that held drift 0 reconnects. In the gate it makes a live kill (stamped `live_t_off` from arrival) and
    its outbox flushes one kill (`batch_t_off`). After the gate its drift sits at `level`."""
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _reconnect(s, net, clock)
    _sample(s, net, clock, level, dt_ms=50)          # the heartbeat that leaves with the hello
    clock["t"] += 300
    _batch_death(s, clock, ps, info, clock["t"] + batch_t_off, 1)
    live_own = clock["t"] + live_t_off
    _death_at(net, clock, ps, info, live_own, 2)
    arrival = clock["t"]
    _burst(net, clock, step_ms=level)
    return s, net, clock, ps, info, live_own, arrival, clock["t"] + batch_t_off


def test_f476_a_normal_reconnect_costs_nothing_the_gate_kills_keep_their_own_time():
    s, net, clock, ps, info, live_own, _arr, _b = _gate_run(0, -400)
    before = _kill_times(s)
    for _ in range(4):
        _sample(s, net, clock, 0)
    assert not s.clock_watch.windows.get(NODE) and _resyncs(net) == []
    assert _kill_times(s) == before and live_own in before, (before, _kill_times(s))


def test_f476_a_reconnect_that_moved_the_offset_rescores_the_live_gate_kill_and_not_the_offline_one():
    s, net, clock, ps, info, live_own, arrival, _b = _gate_run(-20_000, -20_000)
    pre = _kill_times(s)
    assert live_own in pre, pre                        # scored live at its own time: no window yet
    for _ in range(4):
        _sample(s, net, clock, -20_000)
    w = s.clock_watch.windows[NODE]
    assert len(w) == 1 and w[0].get("gate") and w[0]["until"] is not None, w
    times = _kill_times(s)
    assert arrival in times and live_own not in times, (times, arrival, live_own)
    assert any(t < arrival - 4_000 for t in times if t != arrival), "the offline batch kill keeps its own time"
    sc = s._replay(scorer_of(s), s._match_facts(info["match_id"]))
    assert sorted(k["t"] for k in sc.kills) == sorted(times)


def test_f476_a_slow_burst_still_checks_the_post_gate_samples():
    s, net, clock, ps, info = go_live_wired(2, "ffa")
    _baseline(s, net, clock)
    _reconnect(s, net, clock)
    _sample(s, net, clock, -20_000, dt_ms=50)
    clock["t"] += 300
    _death_at(net, clock, ps, info, clock["t"] - 20_000, 1)
    clock["t"] += 11_000                              # no burst lands: the gate times out on the next sample
    _sample(s, net, clock, -20_000, dt_ms=10)
    assert not s.clock_watch.windows.get(NODE), "the sample that closes the gate is not the check"
    for _ in range(3):
        _sample(s, net, clock, -20_000)
    assert s.clock_watch.windows[NODE][-1].get("gate")


def test_f476_the_gate_window_does_not_move_a_later_offline_flush_and_survives_a_restart():
    s, net, clock, ps, info, live_own, arrival, _b = _gate_run(-20_000, -20_000)
    for _ in range(4):
        _sample(s, net, clock, -20_000)
    clock["t"] += 100
    _batch_death(s, clock, ps, info, arrival - 200, 5)           # a late flush dated inside the gate window
    assert arrival - 200 in _kill_times(s)
    ws = s.clock_watch.to_snapshot()[NODE]
    cw = ClockWatch()
    cw.restore({NODE: ws})
    assert cw.windows[NODE][-1].get("gate") is True


def test_f495_a_second_hello_before_the_check_resolves_keeps_the_first_gate_in_the_window():
    """F495: a phone that drops again before its post-gate check resolves must not lose the first gate. The second hello
    keeps the earlier hello's arrival, so the window that the check finally opens covers both gates, and the first gate's
    live kill is still rescored to its arrival."""
    s, net, clock, ps, info, live_own, arrival, _b = _gate_run(-20_000, -20_000)
    _sample(s, net, clock, -20_000)                    # one post-gate sample: the check is not resolved yet
    assert not s.clock_watch.windows.get(NODE), "control: no verdict yet"
    _reconnect(s, net, clock)                          # the phone drops and comes back
    _sample(s, net, clock, -20_000, dt_ms=50)
    _burst(net, clock, step_ms=-20_000)
    for _ in range(4):
        _sample(s, net, clock, -20_000)
    w = s.clock_watch.windows.get(NODE) or []
    assert len(w) == 1 and w[0].get("gate") and w[0]["since"] <= arrival, (w, arrival)
    times = _kill_times(s)
    assert arrival in times and live_own not in times, (times, arrival, live_own)


def test_f495_a_phone_that_flaps_longer_than_the_carry_starts_afresh():
    """F495 cap: a reconnect more than GATE_CARRY_MS after the unresolved gate's hello starts a new interval, so one late
    verdict never rescores the sound time between flaps."""
    from brx_mcp.mc.clockwatch import GATE_CARRY_MS
    s, net, clock, ps, info, live_own, arrival, _b = _gate_run(-20_000, -20_000)
    _sample(s, net, clock, -20_000)                    # unresolved
    clock["t"] += GATE_CARRY_MS + 1_000
    _reconnect(s, net, clock)
    second_hello = clock["t"]
    _sample(s, net, clock, -20_000, dt_ms=50)
    _burst(net, clock, step_ms=-20_000)
    for _ in range(4):
        _sample(s, net, clock, -20_000)
    w = s.clock_watch.windows.get(NODE) or []
    assert len(w) == 1 and w[0]["since"] >= second_hello, (w, second_hello)


def test_f476_a_step_just_after_a_sound_gate_is_not_read_as_a_step_during_it():
    s, net, clock, ps, info, live_own, _arr, _b = _gate_run(0, -400)
    kills = _kill_times(s)
    _sample(s, net, clock, 0)                       # closes the gate
    _sample(s, net, clock, 0, dt_ms=500)            # the check's first sample, at the old level
    for _ in range(4):
        _sample(s, net, clock, 60_000)              # the step, after the gate: the pair above disagrees
    w = s.clock_watch.windows.get(NODE) or []
    assert len(w) == 1 and not w[0].get("gate") and w[0]["until"] is None, w
    assert _kill_times(s) == kills and live_own in kills, (kills, _kill_times(s))


def test_f705_behind_rests_after_mc_s_own_clock_step():
    w = ClockWatch()
    w.note_clock(0, 0)
    assert w.note_clock(10_000, 0) is True                # MC's wall clock jumped 10 s forward
    assert w.behind("n", 2_000, 10_500) is False, "a genuine pickup reads 10 s behind MC's new clock"
    assert w.behind("n", 2_000, 10_000 + MC_STEP_QUIET_MS + 1) is True, "CONTROL: after the quiet period the rule holds"
