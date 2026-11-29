"""The stage MIRRORS the phone -- F102 (the phone control point), F58(b) (the pool-rise events) and F54
(the reload glance), each ported from `app/src/engine.js` and each pinned here with a paired CONTROL:
the old behaviour would have failed, or the neighbouring path is unchanged.

The stage's only purpose is to PREDICT the phone (2026-09-07: seven of nine defects in one night were a
stage/phone divergence the operator had signed off on). ⚠ UNITS: engine.js is on `Date.now()` (ms), the
stage on `time.monotonic` (SECONDS); every test below drives `self.now` by hand through `_Clock`.
"""
from __future__ import annotations

import asyncio
import math
import time

from brx_mcp.fake import FakeConnectionManager, FakeTagger
from brx_mcp.stage import stage as S
from brx_mcp.mc.types import ADVERT_CONTROL_STATE
import pathlib

from brx_mcp.stage.stage import PROBE_LIFE, GunStage, decode_advert_uuid, encode_advert_uuid

CONTESTED = S.HILL_CUES["hill_contested"]["frame"]     # VB0O "Hill Contested"


def audio(mgr, n) -> list[str]:
    return [f for f in since(mgr, n) if f in (CAPTURED, LOST, TICK, PLAYX, CONTESTED)]


async def ticks(st, clock, seconds: float, step: float = 0.1) -> list[float]:
    """Like `run_clock` but at a finer step, so a 0.5 s losing cadence is resolvable too."""
    return await run_clock(st, clock, seconds, step=step)


def gaps(times: list[float]) -> list[float]:
    return [round(b - a, 3) for a, b in zip(times, times[1:])]


async def adv(st, **kw):
    """One scanner callback: inject the advert, then let the callout it may have spawned reach the tx stream
    (the hill lines are written by a task, exactly as on the IR path -- `feed` settles the same way)."""
    st.station_advert(**kw)
    await settle(st)


async def stop(st, id=None):
    st.station_stop(id=id)
    await settle(st)


# ======================================================================================================
# F102 -- the phone CONTROL POINT (kind 5), mirrored from engine.js `_onControlAdvert` / `_hillTick`
# ======================================================================================================

def test_byte_15_taker_is_decoded_and_encoded_as_beacon_js_does():
    """F331: a powerup station's winner rides in byte 15 (`taker`, beacon.js `decodeUuid`); the stage ignored it."""
    u = encode_advert_uuid("station", 4, "powerup", 255, 0, 110, taker=7)
    raw = u.replace("-", "")
    assert raw[30:32] == "07", "taker at byte 15"
    d = decode_advert_uuid(u)
    assert d is not None and d["taker"] == 7 and d["value"] == 110
    # CONTROL: the same advert with byte 15 cleared names nobody
    d0 = decode_advert_uuid(raw[:30] + "00")
    assert d0 is not None and d0["taker"] == 0


def test_the_advert_is_decoded_through_the_phones_byte_layout_not_a_side_door():
    """The stage feeds an injected advert through beacon.js's 16-byte layout: team is byte 9, FLAGS byte 10,
    progress byte 11. A literal UUID lands in the same model as the fields do; anything that is not an Open
    BRX advert, or not a control point, is refused rather than guessed at."""
    u = encode_advert_uuid("station", 7, "control", 1, ADVERT_CONTROL_STATE["held"] | ADVERT_CONTROL_STATE["rising"], 42)
    d = decode_advert_uuid(u)
    assert d == {"role": "station", "id": 7, "kind": "control", "team": 1, "state": 5, "value": 42, "seq": 0, "game": 0, "threshold": 0, "taker": 0,
                 "scope_kinds": 0, "scope": 0}
    raw = u.replace("-", "")
    assert raw[18:20] == "01" and raw[20:22] == "05" and raw[22:24] == "2a", "team / flags / value at bytes 9 / 10 / 11"
    # CONTROL: a flipped magic byte is not ours; a respawn-kind advert is not a control point
    assert decode_advert_uuid("00" + raw[2:]) is None
    st, _, _ = mk_point()
    try:
        st.station_advert(uuid=encode_advert_uuid("station", 1, "respawn", 255, 1, 0))
        assert False, "a respawn advert must be refused by the control-point injector"
    except ValueError as e:
        assert "kind 5" in str(e)
    try:
        st.station_advert(uuid="not-an-advert")
        assert False
    except ValueError:
        pass
    # the literal-UUID route and the fields route write the SAME hill
    st.station_advert(uuid=u, present=True)
    a = dict(st.hill)
    st2, _, _ = mk_point()
    st2.station_advert(id=7, team=1, held=True, rising=True, value=42, present=True)
    b = dict(st2.hill)
    a.pop("at"); b.pop("at")
    assert a == b == {"owner": 1, "from_neutral": False, "source": "station", "site": 7, "progress": 42, "holding": 1,
                      "contested": False, "rising": True, "falling": False, "on_point": True, "letter": None}


def test_domination_ticks_on_a_contested_point_we_own_and_reads_the_hill_letter():
    """hill.js (Domination, 2026-11-02): an owned point scores contested or not, so it still ticks; KOTH pauses (F382).
    The letter comes from MC's `config.stations` (`letterOf`)."""
    async def go():
        for mode, want_ticks in (("domination", True), ("koth", False)):
            st, mgr, clock = mk_point(tid=1, mode=mode)
            await in_play(st)
            st.config["stations"] = [{"id": 1, "kind": "control", "letter": "B"}]   # MC's bundle (`station_ids`)
            await adv(st, id=1, team=None, value=0, present=True)
            await adv(st, id=1, team=1, held=True, value=100, present=True)
            await ticks(st, clock, 3.0)
            assert st.hill["letter"] == "B", st.hill
            n = mark(mgr)
            await adv(st, id=1, team=1, held=True, contested=True, value=100, present=True)
            await ticks(st, clock, 2.5)
            assert (TICK in audio(mgr, n)) is want_ticks, (mode, audio(mgr, n))
    asyncio.run(go())


def test_f666_the_hills_list_mirrors_hill_js():
    """hill.js `hillsView`: every bundle hill by id; a heard one live, an unheard one at its last state with its age."""
    async def go():
        st, mgr, clock = mk_point(tid=1, mode="domination")
        await in_play(st)
        st.config["stations"] = [{"id": 1, "kind": "control", "letter": "A"}, {"id": 2, "kind": "control", "letter": "B"}]
        hills = st._hills_view(st.now())
        assert [(h["site"], h["letter"], h["heard"], h["owner"], h["age_ms"]) for h in hills] == [(1, "A", False, None, None), (2, "B", False, None, None)], hills
        await adv(st, id=2, team=1, held=True, contested=True, falling=True, value=70, present=True)
        b = st._hills_view(st.now())[1]
        assert b == {"site": 2, "letter": "B", "heard": True, "age_ms": 0, "owner": 1, "contested": True, "progress": 70,
                     "holding": 1, "rising": False, "falling": True, "on_point": True}, b
        await stop(st, id=2)                 # the point falls silent
        await ticks(st, clock, 6.0)
        b = st._hills_view(st.now())[1]
        assert b["heard"] is False and b["owner"] == 1 and 5_900 <= b["age_ms"] <= 6_100, b
        assert st.state()["model"]["hills"][1]["owner"] == 1, "the stage page reads it from state().model"
    asyncio.run(go())


def test_a_phone_point_capture_is_announced_and_ticks_on_our_clock_and_the_source_gate_mirrors_the_phone():
    """A first advert is adopted SILENTLY (a point we were not reading tells us nothing about a change of
    hands); the flip to us says "Hill Captured" once; then the possession tick runs off OUR 1 s clock. The
    hill it writes carries `source: 'station'`, which is what `_hill_tick` keys the 4 s window on.

    CONTROL: the same adverts on a game whose `station_source` is `grenade` write NO hill and play nothing
    (engine.js `_hillSourceAllowed`: `station` only when the source is `phone`), and the refusal is logged
    once; a game with NO source is a mode with no hill (F535), which hears neither wire."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        n = mark(mgr)
        await adv(st, id=1, team=None, value=0, present=True)          # neutral, adopted silently
        assert audio(mgr, n) == [] and st.hill["owner"] == S.HILL_REFUSED_TID and st.hill["source"] == "station"
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        assert audio(mgr, n) == [CAPTURED], audio(mgr, n)
        assert st.hill["owner"] == 1 and st.hill["from_neutral"] is True and st.hill["site"] == 1
        n = mark(mgr)
        times = await ticks(st, clock, 9.2)
        assert len(times) >= 2 and all(abs(g - S.HILL_TICK_S) < 0.11 for g in gaps(times)), (times, gaps(times))
        assert audio(mgr, n) and set(audio(mgr, n)) == {TICK}, "only the tick after the callout finished"

        # CONTROL 1: the grenade-sourced game ignores the phone point outright
        g, gm, gclock = mk_point(tid=1, source="grenade")
        await in_play(g)
        n = mark(gm)
        await adv(g, id=1, team=None, value=0, present=True)
        await adv(g, id=1, team=1, held=True, value=100, present=True)
        await ticks(g, gclock, 2.0)
        assert g.hill is None and audio(gm, n) == [], "a grenade game must not hear a phone point"
        assert sum("ignoring the phone control point" in l["text"] for l in g.log) == 1, "logged once, not per advert"
        # ...and the same gate the other way: a phone game ignores the grenade's IR beacon
        n = mark(mgr)
        await feed(st, mgr, clock, NEUTRAL_TO_BLUE[:2])
        assert st.hill["source"] == "station" and CAPTURED not in audio(mgr, n)[1:], "the IR capture word must not re-announce on a phone game"
        assert any("ignoring the grenade hill beacon" in l["text"] for l in st.log)
        # CONTROL 2 (F535, bench 2026-10-16): a game with no source is a mode with no hill (the stage's tdm): it hears
        # neither wire, and says why once. Before F535 "no source = what we hear is it" let a KOTH leftover run in FFA.
        t, tm, _ = mk_point(tid=1, source=None, mode="tdm")
        assert "station_source" not in t.config
        await in_play(t)
        n = mark(tm)
        await adv(t, id=1, team=None, value=0, present=True)
        await adv(t, id=1, team=1, held=True, value=100, present=True)
        assert t.hill is None and audio(tm, n) == [], "a tdm game ignores a phone point"
        assert sum("tdm has no hill" in l["text"] for l in t.log) == 1, "logged once"
    asyncio.run(go())


def test_f382_contested_suppresses_hill_ticks_and_cadence_matches_phone():
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        n = mark(mgr)
        await ticks(st, clock, 12.1)
        before = audio(mgr, n).count(TICK)
        assert before == 3, before
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, contested=True, value=95, present=True)
        await ticks(st, clock, 6.0)
        contested = audio(mgr, n).count(TICK)
        assert contested == 0, "the score tick must stop during a contest"
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, value=95, present=True)
        await ticks(st, clock, 9.1)
        resumed = audio(mgr, n).count(TICK)
        assert resumed == 3, resumed
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, falling=True, value=60, present=True)
        await ticks(st, clock, 10.1)
        losing = audio(mgr, n).count(TICK)
        assert losing == 6, losing
    asyncio.run(go())


def test_the_station_window_is_4s_and_the_grenade_window_is_12s_on_purpose():
    """engine.js `_hillTick` takes its window from `hill.source`: a BLE station advertises continuously, so
    its point goes stale on the §3 presence rule (4 s); a grenade beacons once per ~5 s, so its presence is
    two missed beacons (12 s). Expiry is SILENT on both -- nobody took the point from us."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await stop(st)
        n = mark(mgr)
        # ⚠ The phone's timeline is TWO halves of CONTROL_STALE_S, not one (engine.js's own comment on
        # CONTROL_STALE_MS): app.js hands the engine the Presence snapshot on a TIMER, so `_onControlAdvert`
        # keeps refreshing `hill.at` for as long as the stale entry is still under 4 s old, and only then
        # does `_hillTick` start its own 4 s. A stage that expired at 4 s flat would go quiet four seconds
        # before the player's phone does -- the operator would sign off on a silence players do not get.
        await ticks(st, clock, S.CONTROL_STALE_S + 0.2)
        assert st.hill is not None and st.hill["source"] == "station", "still read off the (<= 4 s old) presence entry"
        await ticks(st, clock, S.CONTROL_STALE_S - 0.4)
        assert st.hill is not None, "just under 2x the window: still fresh"
        await ticks(st, clock, 0.4)
        assert st.hill is None, "a station point expires CONTROL_STALE_S after the entry stopped being read"
        assert LOST not in audio(mgr, n) and any("hill presence expired" in l["text"] for l in st.log)
        assert st.stations == {}, "the presence entry is dropped after 2x the window, like the phone's Presence"
        assert TICK in audio(mgr, n), "we kept ticking (we still held it) right up to the expiry"

        # CONTROL: the grenade point on the SAME stage class outlives 4 s and expires at 12 s
        g, gm, gclock = mk_point(tid=1, source="grenade")
        await in_play(g)
        await feed(g, gm, gclock, NEUTRAL_TO_BLUE[:2])
        n = mark(gm)
        await run_clock(g, gclock, S.CONTROL_STALE_S + 1.0)
        assert g.hill is not None and g.hill.get("source") is None, "a grenade point is still fresh at 5 s"
        await run_clock(g, gclock, S.HILL_PRESENCE_S - S.CONTROL_STALE_S)
        assert g.hill is None and LOST not in audio(gm, n)
    asyncio.run(go())


def test_hill_contested_is_the_holders_line_once_per_stall_and_never_on_the_ir_path():
    """Tony, 2026-10-02: "Hill contested should play whenever you stop scoring points because of the other team's
    presence." Scoring pauses while the point is HELD and contested, so VB0O is the HOLDER's line, once per stall
    episode, again after scoring resumed (no time floor). F75 keeps it off the IR path: a non-capturing IR hit emits nothing."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await ticks(st, clock, S.HILL_CUES["hill_captured"]["s"] + 0.1)     # let "Captured" finish
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, contested=True, falling=True, value=90, present=True)
        assert audio(mgr, n) == [CONTESTED], audio(mgr, n)
        await adv(st, id=1, team=1, held=True, contested=True, falling=True, value=88, present=True)
        assert audio(mgr, n).count(CONTESTED) == 1, "one line per stall, never per advert"
        await adv(st, id=1, team=1, held=True, value=85, present=True)       # scoring resumed, inside the 3 s floor
        await adv(st, id=1, team=1, held=True, contested=True, falling=True, value=84, present=True)
        assert audio(mgr, n).count(CONTESTED) == 1, "a flapping bit inside HILL_CALLOUT_MIN_S says nothing more"
        await ticks(st, clock, S.HILL_CALLOUT_MIN_S + 0.1)
        await adv(st, id=1, team=1, held=True, value=82, present=True)       # scoring resumed
        await adv(st, id=1, team=1, held=True, contested=True, falling=True, value=80, present=True)
        assert audio(mgr, n).count(CONTESTED) == 2, "a new stall after scoring resumed, past the floor, speaks again"
        # CONTROL 1: the attacker, standing ON team 1's point, is not told: it stops team 1's scoring, not theirs
        b, bm, bclock = mk_point(tid=0)
        await in_play(b)
        await adv(b, id=1, team=None, value=0, present=True)
        await adv(b, id=1, team=1, held=True, value=100, present=True)
        n = mark(bm)
        await adv(b, id=1, team=1, held=True, contested=True, value=90, present=True)
        assert audio(bm, n) == [], "team 0 on team 1's point: not their line"
        # CONTROL 2: a capture in the SAME advert wins outright over contested (it would preempt it)
        c, cm, cclock = mk_point(tid=1)
        await in_play(c)
        await adv(c, id=1, team=None, value=0, present=True)
        n = mark(cm)
        await adv(c, id=1, team=1, held=True, contested=True, value=100, present=True)
        assert audio(cm, n) == [CAPTURED], audio(cm, n)
        # CONTROL 3: the IR path -- both real captured streams, no VB0O anywhere
        g, gm, gclock = mk_point(tid=1, source="grenade")
        await in_play(g)
        n = mark(gm)
        await feed(g, gm, gclock, NEUTRAL_TO_BLUE + BLUE_TO_RED)
        assert CONTESTED not in audio(gm, n) and CAPTURED in audio(gm, n) and LOST in audio(gm, n)
    asyncio.run(go())


def test_hill_contested_owed_by_the_floor_is_said_once_it_passes_if_still_a_stall():
    """H-L (review 2026-10-03, engine.js `_hillContestOwed`): the 3 s floor must not swallow a REAL second stall. An
    edge the floor blocks is owed, and said at the first advert past the floor if our point is still held and
    contested; a stall that ended inside the floor owes nothing."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await ticks(st, clock, S.HILL_CUES["hill_captured"]["s"] + 0.1)
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, contested=True, value=98, present=True)
        await ticks(st, clock, 1.0)
        await adv(st, id=1, team=1, held=True, value=98, present=True)                    # scoring resumed
        await adv(st, id=1, team=1, held=True, contested=True, value=97, present=True)    # a second stall, inside the floor
        assert audio(mgr, n).count(CONTESTED) == 1, "the floor holds it back"
        await ticks(st, clock, S.HILL_CALLOUT_MIN_S)
        await adv(st, id=1, team=1, held=True, contested=True, value=97, present=True)    # still a stall past the floor
        assert audio(mgr, n).count(CONTESTED) == 2, "owed, and said once the floor passed"
        await adv(st, id=1, team=1, held=True, contested=True, value=97, present=True)
        assert audio(mgr, n).count(CONTESTED) == 2, "once, not per advert"
        # CONTROL: a stall that ended inside the floor owes nothing
        g, gm, gclock = mk_point(tid=1)
        await in_play(g)
        await adv(g, id=1, team=None, value=0, present=True)
        await adv(g, id=1, team=1, held=True, value=100, present=True)
        await ticks(g, gclock, S.HILL_CUES["hill_captured"]["s"] + 0.1)
        n = mark(gm)
        await adv(g, id=1, team=1, held=True, contested=True, value=98, present=True)
        await adv(g, id=1, team=1, held=True, value=98, present=True)
        await adv(g, id=1, team=1, held=True, contested=True, value=98, present=True)
        await adv(g, id=1, team=1, held=True, value=98, present=True)
        await ticks(g, gclock, S.HILL_CALLOUT_MIN_S + 0.5)
        await adv(g, id=1, team=1, held=True, value=98, present=True)
        assert audio(gm, n).count(CONTESTED) == 1, "nothing owed once scoring resumed"
    asyncio.run(go())


def test_rising_and_falling_together_read_as_direction_unknown_and_falling_alone_doubles_the_tick():
    """Byte 10 is FLAGS, not a packed phase: `rising|falling` CAN both be set (an unauthenticated advert can
    say it) and reads as direction UNKNOWN, never as either -- so it does NOT double the tick. `falling`
    alone (our point draining) halves the tick period to HILL_TICK_LOSING_S: the one audible warning before
    "Hill Lost!"."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await ticks(st, clock, S.HILL_CUES["hill_captured"]["s"] + 0.1)
        both = ADVERT_CONTROL_STATE["held"] | ADVERT_CONTROL_STATE["rising"] | ADVERT_CONTROL_STATE["falling"]
        await adv(st, id=1, team=1, flags=both, value=60, present=True)
        assert st.hill["rising"] is False and st.hill["falling"] is False, "both bits = unknown, not either"
        times = await ticks(st, clock, 6.1)
        assert len(times) >= 2
        assert all(abs(g - S.HILL_TICK_S) < 0.11 for g in gaps(times)), gaps(times)
        await adv(st, id=1, team=1, held=True, falling=True, value=50, present=True)
        assert st.hill["falling"] is True
        times = await ticks(st, clock, 6.1)
        assert len(times) >= 3 and all(abs(g - S.HILL_TICK_LOSING_S) < 0.11 for g in gaps(times)), gaps(times)
        # CONTROL: held + rising (our point being reinforced) is the ordinary cadence
        await adv(st, id=1, team=1, held=True, rising=True, value=70, present=True)
        times = await ticks(st, clock, 6.1)
        assert len(times) >= 2
        assert all(abs(g - S.HILL_TICK_S) < 0.11 for g in gaps(times)), gaps(times)
    asyncio.run(go())


def test_lost_lands_on_the_drain_to_neutral_captured_on_the_rebuild_and_the_3s_floor_bounds_a_flap():
    """Ownership changes only THROUGH neutral on a station: the drain to 0 is "Hill Lost!" for the robbed
    team at the moment they stop holding it, a stranger's build is silent, and our rebuild to 100 is "Hill
    Captured". HILL_CALLOUT_MIN_S floors the transition lines (two phones on one station id flap the owner
    several times a second); the later word still wins by preempting once past the floor."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        clock.advance(S.HILL_CALLOUT_MIN_S)
        n = mark(mgr)
        await adv(st, id=1, team=None, value=0, present=True)             # drained: we LOST it
        assert audio(mgr, n) == [LOST], audio(mgr, n)
        clock.advance(S.HILL_CALLOUT_MIN_S)
        n = mark(mgr)
        await adv(st, id=1, team=0, value=40, present=True)               # red building it: still nobody's
        await adv(st, id=1, team=0, held=True, value=100, present=True)   # red holds it: not our event
        assert audio(mgr, n) == [] and st.hill["owner"] == 0
        await adv(st, id=1, team=None, value=0, present=True)             # red drained: still not ours
        assert audio(mgr, n) == []
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        assert audio(mgr, n) == [CAPTURED]
        # the floor: a flap right after a line is swallowed, and past the floor the next word preempts
        n = mark(mgr)
        clock.advance(0.5)
        await adv(st, id=1, team=None, value=0, present=True)
        assert audio(mgr, n) == [], "a transition inside HILL_CALLOUT_MIN_S of the last line is dropped"
        clock.advance(S.HILL_CALLOUT_MIN_S)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        assert audio(mgr, n) == [], "the owner still matches the last spoken line, so no transition is new"
    asyncio.run(go())


def test_a_control_point_transition_inside_the_floor_is_deferred_until_the_floor_ends():
    """A suppressed engine.js transition stays pending. After expiry a returning owner is adopted silently (hill.js, the
    uncertainty rule): nobody here heard the point change hands."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=1, held=True, value=100)
        n = mark(mgr)
        await adv(st, id=1, team=None, value=0)
        assert audio(mgr, n) == [LOST]
        await adv(st, id=1, team=1, held=True, value=100)
        assert audio(mgr, n) == [LOST], "the recapture waits inside the floor"
        clock.advance(S.HILL_CALLOUT_MIN_S)
        await ticks(st, clock, 0.2)
        assert audio(mgr, n) == [LOST, CAPTURED], audio(mgr, n)

        changed, cm, cc = mk_point(tid=1)
        await in_play(changed)
        await adv(changed, id=1, team=1, held=True, value=100)
        await stop(changed, id=1)
        await ticks(changed, cc, 2 * S.CONTROL_STALE_S + 0.2)
        assert changed.hill is None
        n = mark(cm)
        await adv(changed, id=1, team=0, held=True, value=100)
        assert audio(cm, n) == [], "a different owner back from out of earshot is adopted silently"

        same, sm, sc = mk_point(tid=1)
        await in_play(same)
        await adv(same, id=1, team=1, held=True, value=100)
        await stop(same, id=1)
        await ticks(same, sc, 2 * S.CONTROL_STALE_S + 0.2)
        n = mark(sm)
        await adv(same, id=1, team=1, held=True, value=100)
        assert audio(sm, n) == [], "a returning same owner is not an invented capture"
    asyncio.run(go())


def test_station_owner_memory_bridges_only_the_stale_window():
    """hill.js `rememberedFresh` (the uncertainty rule, 2026-11-02): a point that expired comes back silently, whoever owns it;
    a gap inside the stale window was never out of earshot, so a change across it is heard."""
    async def go():
        away, am, ac = mk_point(tid=1)
        await in_play(away)
        await adv(away, id=1, team=1, held=True, value=100)
        await stop(away, id=1)
        await ticks(away, ac, 2 * S.CONTROL_STALE_S + 0.2)
        assert away.hill is None
        n = mark(am)
        await adv(away, id=1, team=0, held=True, value=100)
        assert audio(am, n) == [], "a different owner after expiry is adopted silently"
        assert away.hill["owner"] == 0

        blip, bm, bc = mk_point(tid=1)
        await in_play(blip)
        await adv(blip, id=1, team=1, held=True, value=100)
        bc.advance(S.CONTROL_STALE_S - 1.0)
        n = mark(bm)
        await adv(blip, id=1, team=0, held=True, value=100)
        assert audio(bm, n) == [LOST], "CONTROL: a change across a gap inside the stale window is heard"
    asyncio.run(go())


def test_hill_loss_waits_until_the_death_scream_ends_without_playx():
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        scream = st.scream_this_life
        scream_s = float(S._snd._catalog()[scream]["duration_s"])
        assert scream and scream_s > 0, "spawn selected a measured death scream"
        prior = tx(mgr)
        assert any(f.startswith("$PSET,") and scream in f for f in prior), "the scream take was written before death"
        await adv(st, id=1, team=1, held=True, value=100)
        mgr.sessions["stage"].record("rx", "$HP,0,0,0,*")
        st.poll()
        await settle(st)
        assert not st.alive

        n = mark(mgr)
        await adv(st, id=1, team=0, held=True, value=100)
        assert audio(mgr, n) == [], "the hill line waits while the native scream plays"
        await ticks(st, clock, max(0.1, scream_s - 0.3))
        assert audio(mgr, n) == [], "no hill PLAYX or line reaches the gun during the scream"
        await ticks(st, clock, 0.5)
        assert audio(mgr, n) == [LOST], ("the scream finishes before the hill line is written", audio(mgr, n),
                                         clock.t, st._hill_scream_until)
    asyncio.run(go())


def test_an_unchanged_station_owner_first_seen_while_armed_is_not_announced_after_spawn():
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await st.connect(GUN)
        await st.arm()
        assert not st.spawned, "the station advert arrives before spawn"
        st.station_advert(id=1, team=1, held=True, value=100, present=True)
        assert st.hill and st.hill["owner"] == 1
        assert st._hill_owner_when_silenced is None
        assert audio(mgr, 0) == [], "the first owner is adopted silently before spawn"
        await st.spawn()
        await settle(st)
        assert st.spawned and st.alive
        n = mark(mgr)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await ticks(st, clock, 4.0)
        assert CAPTURED not in audio(mgr, n), "the unchanged first live advert is not a capture"
    asyncio.run(go())


def test_station_flap_back_to_the_last_spoken_owner_cancels_the_duplicate_pending_line():
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        clock.advance(S.HILL_CALLOUT_MIN_S + 0.1)
        n = mark(mgr)
        await adv(st, id=1, team=None, value=0, present=True)
        assert audio(mgr, n) == [LOST], audio(mgr, n)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        await adv(st, id=1, team=None, value=0, present=True)
        clock.advance(S.HILL_CALLOUT_MIN_S + 0.2)
        n = mark(mgr)
        await ticks(st, clock, 0.2)
        assert audio(mgr, n) == [], "the latest owner matches the last spoken line"
        assert st._hill_pending_callout is None
    asyncio.run(go())


def test_a_transition_while_down_is_said_and_not_repeated_on_revive():
    """engine.js allows a queued station transition line while DOWN. The owner is still remembered so revive
    does not repeat the same line. CONTROL: no change while down means nothing is said on revive."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        st.alive = False                                                       # down: transition alerts remain allowed
        n = mark(mgr)
        await adv(st, id=1, team=None, value=0, present=True)
        assert audio(mgr, n) == [], "the loss waits out the callout floor while down"
        clock.advance(S.HILL_CALLOUT_MIN_S + 0.1)
        await ticks(st, clock, 0.2)
        assert audio(mgr, n) == [LOST], "the pending transition is said while down"
        await adv(st, id=1, team=0, held=True, value=100, present=True)
        st.alive = True
        await adv(st, id=1, team=0, held=True, value=100, present=True)    # first advert back on our feet
        assert audio(mgr, n) == [LOST], audio(mgr, n)
        assert any("control point 1: team 1 -> 2" in l.get("why", "") for l in st.log), "the write names the change while down"
        await adv(st, id=1, team=0, held=True, value=100, present=True)
        assert audio(mgr, n) == [LOST], "said once"
        # CONTROL: down and back with the owner unchanged says nothing
        c, cm, cclock = mk_point(tid=1)
        await in_play(c)
        await adv(c, id=1, team=None, value=0, present=True)
        await adv(c, id=1, team=1, held=True, value=100, present=True)
        cclock.advance(S.HILL_CALLOUT_MIN_S)
        c.alive = False
        n = mark(cm)
        await adv(c, id=1, team=1, held=True, value=100, present=True)
        c.alive = True
        await adv(c, id=1, team=1, held=True, value=100, present=True)
        assert audio(cm, n) == []
    asyncio.run(go())


def test_a_different_site_is_adopted_silently_and_the_latch_holds_the_point_being_read():
    """A: two points are two objectives. The reader LATCHES to the point it is on; a second point in range is
    not read while the first is present, and once the first is gone the second is adopted silently -- walking
    from our own point toward an enemy's must never say "Hill Lost!" for a point nobody took."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        clock.advance(S.HILL_CALLOUT_MIN_S)
        n = mark(mgr)
        await adv(st, id=2, team=0, held=True, value=100, present=False, rssi=-40)   # stronger, enemy-held, not on it
        assert st.hill["site"] == 1 and st.hill["owner"] == 1 and audio(mgr, n) == [], "latched to the point we stand on"
        await stop(st, id=1)
        await ticks(st, clock, S.CONTROL_STALE_S + 0.3)
        assert st.hill is not None and st.hill["site"] == 2 and st.hill["owner"] == 0, "point 2 is read once point 1 is gone"
        assert LOST not in audio(mgr, n), "a different site is adopted silently"
        assert any("different point" in l["text"] for l in st.log)
        # CONTROL: a SAME-site change of hands still speaks
        clock.advance(S.HILL_CALLOUT_MIN_S)
        n = mark(mgr)
        await adv(st, id=2, team=None, value=0, present=True)
        await adv(st, id=2, team=1, held=True, value=100, present=True)
        assert audio(mgr, n) == [CAPTURED]
    asyncio.run(go())


def test_a_new_match_forgets_the_point_and_a_tid_2_listener_is_silent_on_the_station_path_too():
    """engine.js `_resetHill` on a new match (ARM here): game 2 must not inherit game 1's point or its
    once-per-game warnings. And F82 on this path: a NEUTRAL point maps to team 2, so a tid-2 roster cannot
    decide ownership and hears nothing."""
    async def go():
        st, mgr, clock = mk_point(tid=1)
        await in_play(st)
        await adv(st, id=1, team=None, value=0, present=True)
        await adv(st, id=1, team=1, held=True, value=100, present=True)
        assert st.hill and st._control_site == 1
        await st.arm()
        assert st.hill is None and st._control_site is None and st.stations, "the point is forgotten, the operator's adverts are not"
        # F82
        y, ym, yclock = mk_point(tid=2)
        await in_play(y)
        hill_mode(y)   # F535: a tid-2 listener in a hill mode
        n = mark(ym)
        await adv(y, id=1, team=None, value=0, present=True)
        await adv(y, id=1, team=2, held=True, value=100, present=True)    # "held" by 2 = nobody (2 is the neutral sentinel)
        assert y.hill["owner"] == S.HILL_REFUSED_TID and audio(ym, n) == []
        await ticks(y, yclock, 2.0)
        assert audio(ym, n) == [] and any("F82" in l["text"] for l in y.log)
    asyncio.run(go())


# ======================================================================================================
# F58(b) -- the pool-RISE events, mirrored from engine.js `_onHp`'s HUD-moments block
# ======================================================================================================

def mk_gain(**profile):
    """A health-body stage on a driveable clock, with a SOUND on each rise event so the tx stream shows it."""
    clock = StageClock()
    # the fake's delayed $ALCD replies must age on the SAME clock the test drives, not the real wall clock --
    # otherwise a reply queued by an earlier write can come "due" from real CPU load alone (the flaky class).
    mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1, clock=clock)])
    st = GunStage(mgr, None, sleep=_nosleep, now=clock, voice_verdict_sink=lambda _r: None)
    st.set_profile(gun="health", **profile)
    st.patch_presentation({"events": {"healed": {"sound": "VA7H"}, "armour_up": {"sound": "VA7I"}, "shield_up": {"sound": "VA7J"}}})
    return st, mgr, clock


def rise_cues(st) -> dict[str, str]:
    c = st.bundle["cues"]
    return {"healed": c["healed"], "armour_up": c["armour_up"], "shield_up": c["shield_up"]}


async def live(st):
    await st.connect(GUN)
    await st.arm()
    st.bundle["cues"]["countdown"] = ""
    await st.spawn()
    await settle(st)
    st.poll()
    st._arm_life("test"); await settle(st)   # F209: past spawn protection, so the fake gun takes hits
    await settle(st)
    await flush_fake_ammo(st)   # the spawn burst's own delayed $ALCD must not surface mid-test later


def quiet_gun(st, clock) -> None:
    """F478: move the clock to the moment the gun audio model goes silent (the spawn line, a break cue or a grunt still
    sounding), because the phone's pool lines, heartbeat, grunts and poison tick sound all wait for it. No poll: the
    test drives what comes next."""
    free = st._gun_audio.free_at(st._now_ms()) / 1000
    if free > clock.t:
        clock.advance(free - clock.t + 0.001)


def test_a_pool_rise_fires_healed_armour_up_or_shield_up_by_the_biggest_gain_like_the_phone():
    """CONTROL: before this the stage fired none of them (zero occurrences of `healed` in stage.py), so the
    bench could not exercise the heal path at all. The event named is the BIGGEST rise, except that any health rise
    is `healed` (F685); the readout
    repaints for the innermost pool that moved (health first) exactly as a drop does."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        cues = rise_cues(st)
        assert len(set(cues.values())) == 3, cues
        # the gun's own reports, fed through the real rx path (`_on_rx`), one pool at a time
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,45,70,0,*"); await settle(st)                 # what we already hold: no rise, nothing fires
        assert not any(c in since(mgr, n) for c in cues.values())
        clock.advance(1.0)
        quiet_gun(st, clock)                                         # F478: past the spawn line (its take is random)
        n = mark(mgr)
        st._on_rx("$HP,45,70,20,*"); await settle(st)                # a shield grant: shield_up
        assert since(mgr, n).count(cues["shield_up"]) == 1 and any("pool rise: shield_up (shield +20)" in l["text"] for l in st.log)
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,45,45,20,*"); await settle(st)                # a 25 armour hit: the hit path, no rise
        assert not any(c in since(mgr, n) for c in cues.values()) and st.armor == 45
        clock.advance(1.0)
        quiet_gun(st, clock)                                         # F478: past the shield_up line
        n = mark(mgr)
        st._on_rx("$HP,45,70,20,*"); await settle(st)                # armour back to 70 (+25): armour_up
        assert since(mgr, n).count(cues["armour_up"]) == 1 and cues["healed"] not in since(mgr, n)
        assert any("pool rise: armour_up (armor +25)" in l["text"] for l in st.log)
        # take health damage, then heal: healed
        clock.advance(1.0)
        st._on_rx("$HP,20,0,0,*"); await settle(st)                  # a big hit through to health
        assert st.hp == 20 and st.armor == 0
        clock.advance(1.0)
        quiet_gun(st, clock)                                         # F478: a pool line waits for a silent gun (announcer P1)
        n = mark(mgr)
        st._on_rx("$HP,40,0,0,*"); await settle(st)                  # +20 health: healed
        assert cues["healed"] in since(mgr, n) and cues["armour_up"] not in since(mgr, n)
        # F685 review: any health rise is a heal (t15 ships empty, so only this line says it): health +5 and
        # armour +70 in one frame is `healed`, though the log names the biggest rise
        clock.advance(1.0)
        quiet_gun(st, clock)
        n = mark(mgr)
        st._on_rx("$HP,45,70,0,*"); await settle(st)
        assert cues["healed"] in since(mgr, n) and cues["armour_up"] not in since(mgr, n)
        assert any("pool rise: healed (armor +70)" in l["text"] for l in st.log)
        # ...and the readout repainted for the INNERMOST pool that moved (health first), gain or drop alike
        assert st._readout_last_pool == "health"
    asyncio.run(go())


def test_a_rise_above_the_armed_ceiling_is_a_misread_pset_not_a_pickup_and_is_never_voiced():
    """HUD QA R2-02 x F341: a `$PSET` the gun misread reports `$HP,4545,7070` -- a rise of 4500 health and 7000 armour.
    The phone neither floats nor voices it (engine.js `_gainOverCeiling`), so the stage must not either. CONTROL: a
    rise back up TO the ceiling still says armour_up."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        cues = rise_cues(st)
        clock.advance(1.0)
        st._on_rx("$HP,45,40,0,*"); await settle(st)                  # a 30 armour hit
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,4545,7070,0,*"); await settle(st)              # the misread `$PSET`: above 45/70
        assert not any(c in since(mgr, n) for c in cues.values()), "a pool above the armed ceiling was voiced as a gain"
        assert any("above the armed ceiling: no gain event" in l["text"] for l in st.log)
        clock.advance(1.0)
        st._on_rx("$HP,45,40,0,*"); await settle(st)                  # back in range (what a repair gives)
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,45,70,0,*"); await settle(st)                  # CONTROL: +30 armour up to the ceiling
        assert since(mgr, n).count(cues["armour_up"]) == 1
    asyncio.run(go())


def test_a_frame_that_damages_and_grants_in_one_tick_is_a_hit_when_the_total_fell_and_the_gain_is_dropped():
    """F14: engine.js tests `dmg > 0` (the TOTAL went down) before it looks for gains, so a frame that costs
    30 armour and grants 10 shield is a hit with no gain event; a frame that costs 10 and grants 30 is a gain
    (the total rose) and the hit path is skipped. CONTROL: the plain gain still fires."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        cues = rise_cues(st)
        clock.advance(1.0)
        st._on_rx("$HP,45,70,0,*"); await settle(st)                 # sync the model (no change vs the model: nothing fires)
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,45,40,10,*"); await settle(st)                # -30 armour, +10 shield: net loss = HIT
        assert cues["shield_up"] not in since(mgr, n), "the HIT wins: no gain event"
        assert any("the HIT wins" in l["text"] for l in st.log) and st.armor == 40 and st.shield == 10
        clock.advance(1.0)
        n = mark(mgr); k = len(st.log)
        st._on_rx("$HP,45,30,40,*"); await settle(st)                # -10 armour, +30 shield: net rise = GAIN
        assert since(mgr, n).count(cues["shield_up"]) == 1 and any("pool rise: shield_up (shield +30)" in l["text"] for l in st.log)
        assert not any("hit_taken" in l["text"] or "pain" in l["text"] for l in list(st.log)[k:]), "a net rise is not a hit"
    asyncio.run(go())


def test_a_rise_inside_the_rare_moment_guard_is_dropped_and_after_it_fires():
    """engine.js keeps ONE HUD moment slot: a gain landing within RARE_GUARD_MS of a kill / redeploy / down /
    match_over moment is dropped (the rarer moment survives to be rendered). Mirrored so the bench does not
    play a heal line the phone stays silent on. CONTROL: past the guard the same frame fires."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        cues = rise_cues(st)
        clock.advance(1.0)
        st._on_rx("$HP,45,70,0,*"); await settle(st)
        st.kill()                                                    # the kill moment, now
        n = mark(mgr)
        st._on_rx("$HP,45,70,20,*"); await settle(st)
        assert cues["shield_up"] not in since(mgr, n) and any("dropped -- inside" in l["text"] and "kill moment" in l["text"] for l in st.log)
        clock.advance(S.RARE_GUARD_S + 0.01)
        quiet_gun(st, clock)                                         # F478: and past the kill line, so the pool line finds a silent gun
        n = mark(mgr)
        st._on_rx("$HP,45,70,40,*"); await settle(st)
        assert cues["shield_up"] in since(mgr, n)
        # the same guard after a revive (the redeploy moment)
        await st.ir("kill"); st.poll(); await settle(st)
        assert not st.alive
        clock.advance(2.0)
        await st.revive(); await settle(st)
        n = mark(mgr)
        st._on_rx("$HP,45,70,70,*"); await settle(st)                # the shield blip lands inside the redeploy guard
        assert cues["shield_up"] not in since(mgr, n)
    asyncio.run(go())


# ======================================================================================================
# F54 -- the reload glance, mirrored from engine.js `_reloadPulled` / `_gunReadoutReloadGlance`
# ======================================================================================================

def mk_reload():
    clock = StageClock()
    # same clock on both sides (see mk_gain): the fake's ALCD delay must age on the test's own driven time.
    mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1, clock=clock)])
    st = GunStage(mgr, None, sleep=_nosleep, now=clock, voice_verdict_sink=lambda _r: None)
    return st, mgr, clock


async def flush_fake_ammo(st, mgr=None):
    """Force any delayed `$ALCD` reply through before a test (or a shared fixture such as `live()`) injects
    a newer gun report, as if the round trip had already landed. The fake and the stage share one clock
    (mk_reload/mk_stun/mk_gain), so a small deterministic jump -- comfortably past `_ALCD_WRITE_DELAY_S`
    (0.04 s) but well under the shortest real timer a test drives (`ACC_ECHO_S` 0.7 s) -- is enough to make
    it due; `mgr.pump()` then delivers it (independent of any write, unlike the old real-sleep loop, so
    nothing races under CPU load) and `poll()` lets the stage react before the fresher report lands. Left
    undrained, it would otherwise surface later, out of the test's narrative order, the moment some OTHER
    write (a nag, a stun, a swap) next calls the fake's `drain()` -- the flaky class this closes."""
    mgr = mgr or st.mgr
    tagger = mgr.taggers[GUN]
    advance = getattr(st.now, "advance", None)
    if advance is not None:
        advance(0.1)
    mgr.pump()
    st.poll()
    await settle(st)
    assert not tagger._pending, "the fake gun's delayed ammo replies did not drain"


# ======================================================================================================
# F259 -- the node's own magazine account, mirrored from engine.js `_acctLive` / `_acctPress` / `_acctAmmo`
# ======================================================================================================

def test_the_stun_restore_carries_the_nodes_own_magazine_account_not_the_last_alcd():
    """F259 (bench 2026-09-18): every `$AMMO` the node writes decides what the player is left holding, and the
    gun's `$ALCD` is always a little late -- the round has left by the time the frame lands. The phone's
    accuracy writer restored the last count it had RECEIVED and so handed spent rounds back until the magazine
    never emptied. The stage has no accuracy writer, but its STUN restore carries a count too, and it had the
    same staleness in it.

    CONTROL: the account tracks the gun exactly while nothing is in flight, and a press the gun never answers
    expires rather than holding the account down for the rest of the life."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.config["stun"] = {"duration_s": 4}          # `stun_enabled` reads the live config, as engine.js does
        assert st.stun_enabled
        st.alcd(mag=20, reserve=200); await settle(st)
        assert st._acct_live(0) == 20, "CONTROL: with nothing in flight the account is the gun's own number"
        # the trigger press: the round is leaving NOW, and its $ALCD has not landed
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._acct_live(0) == 19, "the press must book the round straight away -- it is the earliest evidence"
        n = mark(mgr)
        st._stun(); await settle(st)
        assert "$AMMO,0,0,0,1,*" in since(mgr, n), "pre-condition: the stun must disarm slot 0"
        clock.advance(st.stun_s + 0.1); st.poll(); await settle(st)
        assert st.stunned is None, "pre-condition: the stun must have expired"
        assert "$AMMO,0,19,200,1,*" in since(mgr, n), \
            f"the restore handed back a round the player had already spent: {since(mgr, n)}"
        # CONTROL: a press the gun never answers expires, so a mis-modelled press cannot hold the count down
        # for the rest of the life. ONE press is outstanding here, not two: the stun above ran the clock past
        # TRIGGER_NO_FIRE_S, so the earlier press is gone. It used to STACK -- `_acct_live` merely ignored an
        # expired press and left the count on the account, so the next pull added to it -- and on a 2-round
        # magazine (five shipping weapons carry one) two unanswered pulls took the account to zero while the
        # gun was loaded, which `_live_ammo` then wrote to the gun as `$AMMO,<slot>,0` (polish review
        # 2026-09-18). An expired press is now CLEARED.
        # Bug 3a: the restore's own `$AMMO,0,19` opened the account at 19 (`_acct_wrote_rows`), so that is the base now.
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._acct_live(0) == 18, "one outstanding press, not a stale one stacked under it"
        clock.advance(st.TRIGGER_NO_FIRE_S + 0.1)
        assert st._acct_live(0) == 19, "unanswered presses must expire; the number the gun was given wins"
    asyncio.run(go())


def test_the_account_takes_the_guns_number_whenever_nothing_is_in_flight():
    """The gun always wins. The account exists to cover the gap between a round leaving and its `$ALCD`, never
    to hold an opinion about the magazine: one frame outside the echo window re-seats it outright."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=20, reserve=200); await settle(st)
        st._shot_acct[0] = {"mag": 3, "fired": 2, "at": 0.0, "res": None, "echo_until": 0.0, "echo_expect": None}
        st.alcd(mag=18, reserve=200); await settle(st)
        assert st._acct_live(0) == 18, "the account must take the gun's number, never argue with it"
        assert st._acct_echoing(0) is False
    asyncio.run(go())


def test_the_echo_window_covers_both_answers_to_a_write_and_neither_reads_as_fire():
    """F259 (bench 2026-09-18), the oscillation, mirrored. The node writes `$AMMO,0,6`; the gun answers
    `$ALCD 32` (its `$WEAP` reset) and then `$ALCD 6` (the restore landing). Judging those one at a time --
    refusing the rise, then taking the fall as a 26-round decrement -- is what fed the phone's recoil burst
    counter and made its accuracy writer flap for nine seconds after the player stopped shooting.

    CONTROL: a real round outside the window still costs the account one, and still reads as one round spent."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)   # bug 3a: the head's and the spawn's own echoes land first, as on a real link
        st.alcd(mag=6, reserve=200); await settle(st)
        assert st._acct_live(0) == 6
        st._acct_wrote(0, 6, weap=True)            # the node writes $WEAP + $AMMO,0,6
        st._last_spent = 0
        st.alcd(mag=32, reserve=200); await settle(st)     # answer 1: the $WEAP reset, back to the compiled clip
        assert st._acct_live(0) == 6, "the reset echo must not move the account"
        assert st._last_spent == 0, "and must not read as rounds fired"
        st.alcd(mag=6, reserve=200); await settle(st)      # answer 2: our own restore landing
        assert st._acct_live(0) == 6, "the restore echo must not move the account either"
        assert st._last_spent == 0, "the node read its OWN write back as 26 rounds fired -- that is the bench oscillation"
        assert st._acct_echoing(0) is False, "the gun reporting the written number must close the window early"
        st.alcd(mag=5, reserve=200); await settle(st)      # CONTROL: a real round
        assert st._acct_live(0) == 5 and st._last_spent == 1
    asyncio.run(go())


def test_cross_lane_6_an_older_writes_echo_after_a_newer_write_is_never_rounds_spent():
    """Cross-lane #6 + r1 M1/M2 (ammo.js `acctWrote`/`acctAmmo`, app/test/powerups.test.mjs). A zero write with a `$WEAP`,
    then a positive write before its echo: the zero write's reset and its zero land after the newer write and are that
    write landing, not rounds fired. Once the NEWEST write's echo has landed, a frame at an older count is a real round."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=6, reserve=200); await settle(st)
        st._acct_wrote(0, 0, 0, weap=True)        # the zero re-equip ($WEAP + $AMMO,0,0)
        st._acct_wrote(0, 2, 0)                   # the restore, before the zero write's echo
        st._last_spent = 0
        st.alcd(mag=2, reserve=0); await settle(st)    # the zero write's $WEAP reset
        st.alcd(mag=0, reserve=0); await settle(st)    # the zero write's own count
        assert st._last_spent == 0, "the older write's echo read as rounds spent"
        st.alcd(mag=2, reserve=0); await settle(st)    # the restore's echo
        assert st._acct_live(0) == 2 and st._last_spent == 0
        # r1 M1: writes 1 then 2; the echo of 1 is lost; after the echo of 2, a frame at 1 is a real round
        st._acct_wrote(0, 1, 0); st._acct_wrote(0, 2, 0)
        st.alcd(mag=2, reserve=0); await settle(st)
        st.alcd(mag=1, reserve=0); await settle(st)
        assert st._acct_live(0) == 1 and st._last_spent == 1, "a real round after the newest echo must be booked"
    asyncio.run(go())


def test_cross_lane_r2_h2_writes_at_equal_counts_each_keep_their_own_echo():
    """Cross-lane r2 H2 (ammo.js `acctWrote`): writes at 2, 2 then 3. Both 2-echoes and the 3-echo book nothing."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=6, reserve=200); await settle(st)
        st._acct_wrote(0, 2, 200); st._acct_wrote(0, 2, 200); st._acct_wrote(0, 3, 200)
        st._last_spent = 0
        for m in (2, 2, 3):
            st.alcd(mag=m, reserve=200); await settle(st)
            assert st._last_spent == 0, f"the echo at {m} read as rounds spent"
        assert st._acct_live(0) == 3
    asyncio.run(go())


def test_cross_lane_r2_h1_a_lost_older_weap_write_does_not_take_the_newest_echo_for_its_reset():
    """Cross-lane r2 H1 (ammo.js `acctAmmo`): the older zero re-equip resets to a clip of 2 and its echoes are lost; the
    restore of one round echoes 1, which is the newest write landing, so the round after it is booked."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=6, reserve=200); await settle(st)
        st._acct_wrote(0, 0, 0, weap=True, reset=2)
        st._acct_wrote(0, 1, 0)
        st._last_spent = 0
        st.alcd(mag=1, reserve=0); await settle(st)
        st.alcd(mag=0, reserve=0); await settle(st)
        assert st._last_spent == 1 and st._acct_live(0) == 0, "the round after the newest echo must be booked"
    asyncio.run(go())


def test_the_echo_never_reaches_the_screen_the_displayed_ammo_does_not_rise():
    """F259 (bench 2026-09-18), display half. Tony, with the account already correct: "it shoots up to 32
    while shooting and it shoots up again once, it syncs on trigger release." While a write is in flight the
    gun briefly reports the magazine its own `$WEAP` reset gave it, and the screen rendered that raw number.
    The node knew the true count throughout.

    CONTROL: outside the window the gun's number goes straight to the screen, exactly as before."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=6, reserve=200); await settle(st)
        assert st.ammo == 6 and st.reserve == 200
        st._acct_wrote(0, 6, 200, weap=True)            # the node writes $WEAP + $AMMO,0,6,200
        st.alcd(mag=32, reserve=384); await settle(st)   # the $WEAP reset, reported by the gun
        assert st.ammo == 6, "the reset magazine reached the screen -- that is the flash to 32 Tony saw"
        assert st.reserve == 200, "and the reset reserve reached it too"
        st.alcd(mag=6, reserve=200); await settle(st)    # our own restore landing, which closes the window
        assert st.ammo == 6
        st.alcd(mag=5, reserve=200); await settle(st)    # CONTROL: a real round, outside the window
        assert st.ammo == 5, "outside the window nothing changes: the gun's number goes straight to the screen"
    asyncio.run(go())


def test_the_echo_window_expires_so_a_write_the_gun_never_answers_hands_the_slot_back():
    """The window is a backstop, not a latch: a write the gun never confirms must not leave the node holding
    an opinion about the magazine for the rest of the life."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=6, reserve=200); await settle(st)
        st._acct_wrote(0, 6)
        clock.advance(st.ACC_ECHO_S + 0.01)
        assert st._acct_echoing(0) is False
        st.alcd(mag=30, reserve=200); await settle(st)
        assert st._acct_live(0) == 30, "and the gun wins again"
    asyncio.run(go())


def test_a_press_the_gun_has_not_answered_is_outstanding_until_it_does_or_it_expires():
    """engine.js gates its CLOCK-driven writes on this (`shotInFlight`): a write takes 30-90 ms to reach the
    gun, so one sent while a round is on its way out would land after it and put the round back."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=20, reserve=200); await settle(st)
        assert st._acct_outstanding(0) is False
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._acct_outstanding(0) is True, "a press the gun has not reported must read as a round in flight"
        st.alcd(mag=19, reserve=200); await settle(st)
        assert st._acct_outstanding(0) is False, "and the gun reporting it must clear that"
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._acct_outstanding(0) is True
        clock.advance(st.TRIGGER_NO_FIRE_S + 0.1)
        assert st._acct_outstanding(0) is False, "a press the gun NEVER answers must expire, not latch"
    asyncio.run(go())


def test_a_press_the_stage_says_cannot_fire_is_never_booked():
    """`_await_shot`'s stand-down table already models every press that produces no round. The account books a
    round only where one is owed, so a dry trigger, a swap or a stun cannot walk the magazine down."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=10, reserve=200); await settle(st)
        st.switching = {"at": st.now(), "from": 0}
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._shot_acct[0]["fired"] == 0, "a press mid-swap produces no round, so it must not book one"
        st.switching = None
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._shot_acct[0]["fired"] == 1, "CONTROL: the same press with nothing in the way IS booked"
        st._shot_acct[0] = {"mag": 0, "fired": 0, "at": 0.0, "res": None, "echo_until": 0.0, "echo_expect": None}
        st._inject_rx("$BUT,0,1,*"); await settle(st)
        assert st._shot_acct[0]["fired"] == 0, "a dry trigger on an empty magazine must not book a round"
    asyncio.run(go())


def test_the_compiled_readout_carries_the_glance_length_2s_day_1s_night():
    """A16 §3.1: `reload_glance_s` rides the bundle (2 s day, 1 s night); the stage reads it, never a literal."""
    st, _, _ = mk_reload()
    assert st.bundle["gun"]["readout"]["reload_glance_s"] == 2
    st.set_profile(night=True)
    assert st.bundle["gun"]["readout"]["reload_glance_s"] == 1
    assert st.state()["readout"]["timings"]["reload_glance_s"] == 1


def test_the_reload_glance_repaints_the_last_moved_pool_solid_for_reload_glance_s_even_after_the_hold_reverted():
    """The handle pull ($BUT,2,1) glances whichever pool most recently MOVED this life, at its CURRENT level,
    SOLID (no lead, no blink, no animation), for `reload_glance_s` -- then rest. It works after the ordinary
    hold has already reverted to rest, which is why `_readout_last_pool` must survive that revert.

    CONTROL 1: with no reserve known (no `$ALCD` yet -- the gun only reports ammo on a shot) the pull is
    ignored, on the phone too. CONTROL 2: before this lane the stage had no reload path at all."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        readout = install_levels_readout(st, hold_s=0.3, lead_ms=1, blink_gap_ms=1, step_ms=1, blink_ms=1)
        readout["reload_glance_s"] = 0.7
        assert st._gun_taken
        st._level_state["health"] = 6
        st.hp = 4                                                    # max 6 -> level 4 (whole: no blink)
        st._readout_paint("health"); await settle(st)
        assert tx(mgr)[-1] == "REST" and st._readout_last_pool == "health", "the hold ran and reverted; the pool is remembered"
        sleeps: list[float] = []
        real_sleep = st.sleep
        async def recording(s):
            sleeps.append(s); await real_sleep(s)
        st.sleep = recording
        # CONTROL 1: reserve unknown -> ignored
        n = mark(mgr)
        st.reload(); await settle(st)
        assert since(mgr, n) == [] and st.reloading is None and any("no reserve known" in l["text"] for l in st.log)
        st.alcd(mag=10, reserve=20); await settle(st)
        assert st.reserve == 20 and st.ammo == 10
        n = mark(mgr)
        st.reload(); await settle(st)
        assert since(mgr, n) == ["L4", "REST"], since(mgr, n)      # SOLID, once, then rest -- no L0 blink, no steps
        # F123: the pull now also arms the reload WATCHDOG, whose one sleep is the takeover deadline
        # -- so the glance is the FIRST sleep, and hold_s (0.3) is nowhere. The deadline is the ACTIVE
        # weapon's own reload (the stage's slot 0 is the AR: 1.4 s) plus max(0.6, 0.5 x 1.4) = 2.1 s;
        # it was 2.25 while the stage hardcoded 1.5 s for every gun (polish review 2026-09-12).
        assert sleeps[0] == 0.7 and 0.3 not in sleeps, f"the glance holds for reload_glance_s, not hold_s: slept {sleeps}"
        assert [round(x, 3) for x in sleeps[1:]] == [2.1], f"the watchdog sleeps once, to the deadline, and never spins: {sleeps}"
        assert st.reloading and st.reloading["slot"] == 0
        # the glance shows the CURRENT level even if the pool changed since the last paint
        st.hp = 2
        n = mark(mgr)
        st.reload(); await settle(st)
        assert since(mgr, n) == ["L2", "REST"], since(mgr, n)
        # F123: the mag coming back on that slot ends the reload only when it reaches the CAP (engine.js
        # `_onAmmo`: a rise FEEDS the takeover -- a shell-by-shell chain must not clear on shell #1). Short of
        # the cap it keeps waiting; at the cap it books a filled outcome.
        cap = st.reloading["cap"]
        assert cap is not None and cap > 11, f"the test needs a known spawn cap above the partial mag: {cap}"
        st.alcd(mag=11, reserve=0, slot=0)
        assert st.reloading is not None and st.reloading["mag"] == 11, "a partial refill keeps the takeover open"
        st.alcd(mag=cap, reserve=0, slot=0)
        assert st.reloading is None and st.reload_outcome and st.reload_outcome["ok"] and st.reload_outcome["filled"], st.reload_outcome
    asyncio.run(go())


def test_the_glance_cancels_an_animation_in_flight_and_a_later_drop_cancels_the_glances_revert():
    """A glance is a peek, not an animation: it cancels a drop/gain/blink in flight (engine.js bumps `_roGen`).
    And the other way round: a drop landing during the glance owns the strip -- the glance's pending revert
    must not write REST under the new animation (engine.js's hold poll defers to `_roAnimating`)."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        readout = install_levels_readout(st, hold_s=0.3, lead_ms=1, blink_gap_ms=1, step_ms=1, blink_ms=1)
        readout["reload_glance_s"] = 0.7
        st.alcd(mag=10, reserve=20)
        st._level_state["health"] = 6
        st.hp = 3
        st._readout_paint("health")                                  # a drop 6 -> 3, scheduled but not yet run
        st.reload()                                                  # the glance lands first
        await settle(st)
        new = tx(mgr)[tx(mgr).index("L3"):]
        assert new == ["L3", "REST"], f"the glance cancelled the drop outright: {new}"
        # now a drop DURING a glance: use a sleep that yields so the glance's revert is still pending
        pend: list = []
        async def yielding(s):
            pend.append(s); await asyncio.sleep(0)
        st.sleep = yielding
        st.hp = 5
        st._level_state["health"] = 5; st._level_current = None
        n = mark(mgr)
        st.reload()
        st.hp = 2
        st._readout_paint("health")                                  # a drop 5 -> 2 while the glance is up
        await settle(st)
        new = since(mgr, n)
        assert new[0] == "L5" and "L2" in new and new[-1] == "REST", new
        assert new.index("REST") > new.index("L2"), "REST came from the drop's own hold, after its last step -- not from the glance's revert mid-animation"
        assert new.count("REST") == 1, new
    asyncio.run(go())


def test_alt_bounce_is_ignored_and_a_double_alt_190_ms_apart_counts_twice():
    """engine.js `_onButton` (bench 2026-11-14): an ALT press 1 ms after its release is contact bounce, not a swap back."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st.alcd(mag=10, reserve=20); await settle(st)
        start = st.active_slot
        st._on_rx("$BUT,1,1,*"); clock.advance(0.137); st._on_rx("$BUT,1,0,*")
        clock.advance(0.001); st._on_rx("$BUT,1,1,*"); clock.advance(0.004); st._on_rx("$BUT,1,0,*")
        assert st.active_slot != start, "one press: one swap"
        assert sum("ALT bounce ignored" in l["text"] for l in st.log) == 1
        clock.advance(3.0); st.poll(); await settle(st)
        back = st.active_slot
        st._on_rx("$BUT,1,1,*"); clock.advance(0.09); st._on_rx("$BUT,1,0,*")
        clock.advance(0.1); st._on_rx("$BUT,1,1,*"); clock.advance(0.09); st._on_rx("$BUT,1,0,*")
        assert st.active_slot == back, "two presses: there and back"
        assert sum("ALT bounce ignored" in l["text"] for l in st.log) == 1
    asyncio.run(go())


def test_polish_r1_a_lost_bounce_release_does_not_eat_the_next_real_release():
    """engine.js `_onButton` (polish r1): a bounced press whose release the link lost held a marker that ate the next real
    release, so the lever read as held for ever. Now the bounce undoes its release instead."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st._on_rx("$BUT,2,1,*"); clock.advance(0.12); st._on_rx("$BUT,2,0,*")
        clock.advance(0.002); st._on_rx("$BUT,2,1,*")          # bounce; its release never arrives
        clock.advance(2.0); st._on_rx("$BUT,2,1,*"); clock.advance(0.1); st._on_rx("$BUT,2,0,*")
        assert st.held == {}, st.held
    asyncio.run(go())


def test_polish_r1_a_clock_step_back_is_no_bounce():
    """engine.js `_onButton` (polish r1): a press after the clock stepped back past the release is a real press."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st._on_rx("$BUT,2,1,*"); clock.advance(0.09); st._on_rx("$BUT,2,0,*")
        clock.advance(-0.5)                                      # the synced clock steps back past the release
        st._on_rx("$BUT,2,1,*")
        assert not any("bounce ignored" in l["text"] for l in st.log)
        assert 2 in st.held
    asyncio.run(go())


def test_a_real_reload_is_but_2_1_the_release_and_a_two_slot_alt_are_not_and_death_clears_it():
    """The trigger the phone reacts to is the press half of the reload button (`$BUT,2,1`); the release
    (`,0`) and an ALT press on a two-weapon loadout are not reloads. Death clears the reload in flight."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        await flush_fake_ammo(st, mgr)
        st._arm_life("test"); await settle(st)   # F209: past spawn protection, so the kill below lands
        st._on_rx("$ALCD,10,100,0,20,0,*")
        g = mgr.taggers[GUN]; g.mag[0], g.reserve[0] = 10, 20   # the fake gun holds what it "reported": its death $LCD carries it
        st._on_rx("$BUT,2,0,*")
        assert st.reloading is None, "the release is not a pull"
        st._on_rx("$BUT,1,1,*")
        assert st.reloading is None and st._slot_count() == 2, "ALT on two slots is a swap, not a reload"
        st._on_rx("$ALCD,5,100,1,20,0,*")
        clock.advance(0.1); st._on_rx("$BUT,2,1,*")   # a real pull, past BUTTON_BOUNCE_S after the release above
        assert st.reloading and st.reloading["slot"] == 1
        await st.ir("kill"); st.poll(); await settle(st)
        assert not st.alive and st.reloading is None, "the gun stops the reload when you drop; so does the model"
        await st.revive(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the new life's gun spawn wait (SR23)
        # bug 3a: the revive's own `$AMMO` rows are the new life's counts (`_acct_wrote_rows`); the last life's 10/20 is gone
        assert st.reloading is None and st._prev_ammo.get(0) != 10 and st._prev_reserve.get(0) != 20, "revive clears slot memory"
        assert set(st._prev_ammo) <= set(st._spawn_ammo()), st._prev_ammo
        assert st.reserve == 20, "revive keeps the last reserve the gun reported"
        # a full mag with reserve: the gun ignores the pull
        st._on_rx("$ALCD,30,100,0,20,0,*")
        st.bundle["spawn"] = [f for f in st.bundle["spawn"]] + ["$AMMO,0,30,20,1,*"]
        st._on_rx("$BUT,2,1,*")
        assert st.reloading is None and any("mag full" in l["text"] for l in st.log)
    asyncio.run(go())


def test_alt_on_an_empty_slot_1_only_reloads_with_easy_reload():
    """Bench 2026-09-17 (match 592e444eff): "the alt button is reloading the charge rifle" -- with an
    empty slot 1, compile.py now maps ALT to fn 98 (inert) unless the player wears easy_reload, which
    keeps ALT -> fn 97 (RELOAD) on purpose (loadout.md §2 `alt_reload`). Mirrors engine.js `_altPressed`.
    The stage's fixed player normally carries two weapons (`recompile`), so `_slot_count` is patched here
    to simulate the empty slot the real one-weapon loadout leaves."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st._slot_count = lambda: 1
        st._on_rx("$ALCD,10,100,0,20,0,*")
        st._on_rx("$BUT,1,1,*")
        assert st.reloading is None, "no easy_reload: ALT (fn 98) does nothing"
        # S50: the live shape is the per-player override, not the retired perk pick.
        st.player["loadout"]["overrides"] = {"easy_reload": True}
        st._on_rx("$BUT,1,1,*")
        assert st.reloading and st.reloading["slot"] == 0, "easy_reload override: ALT (fn 97) reloads"
    asyncio.run(go())


# ======================================================================================================
# F57 -- the hit that ARMS low_health plays the alert only, and stamps the pain gate (engine.js `_onHp`)
# ======================================================================================================

def pains(st, k: int) -> list[str]:
    return [l["why"] for l in list(st.log)[k:] if l["kind"] == "tx" and l["why"].startswith("pain ")]


def test_the_low_health_crossing_plays_no_grunt_and_silences_the_next_600ms():
    """CONTROL 1: a health hit at 16 HP (not under 15) grunts as before. The crossing hit (16 -> 14) plays the
    low-health alert ONLY -- the old stage grunted under it. A hit inside PAIN_GAP_S of the alert is silent
    too (the gate was stamped by the crossing), and CONTROL 2: a hit past the gap grunts again."""
    # engine.js `_hpHitTaken`: a drop books a hit (and its grunt) only with a word inside 1000 ms, so each drop has one
    WORD = "$HIR,4,0,19,2,9,0,3,*"
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        assert st.bundle["cues"].get("hurt"), "the profile carries the low-health line"
        clock.advance(1.0)
        st._on_rx("$HP,45,0,0,*"); await settle(st)                  # armour gone, health full: sync
        clock.advance(1.0)
        k = len(st.log)
        st._on_rx(WORD); st._on_rx("$HP,16,0,0,*"); await settle(st)                  # 29 dmg to health at 16 HP: grunts (short pain)
        assert pains(st, k) and pains(st, k)[0].startswith("pain short"), pains(st, k)
        assert st.bundle["cues"]["hurt"] not in since(mgr, 0)[-3:], "16 is not under 15: no alert yet"
        clock.advance(S.PAIN_GAP_S + 0.1)                            # well past the gap the grunt above started
        k = len(st.log); n = mark(mgr)
        st._on_rx(WORD); st._on_rx("$HP,14,0,0,*"); await settle(st)                  # the CROSSING: 16 -> 14
        assert st.bundle["cues"]["hurt"] in since(mgr, n), "the low-health alert played"
        assert pains(st, k) == [], "F57: no grunt under the alert"
        assert any("armed the low-health alert (F57)" in l["text"] for l in list(st.log)[k:])
        assert st._last_pain_at == clock.t, "the pain gate was stamped by the crossing"
        clock.advance(0.3)
        k = len(st.log)
        st._on_rx(WORD); st._on_rx("$HP,12,0,0,*"); await settle(st)                  # inside PAIN_GAP_S of the alert: silent
        assert pains(st, k) == [] and any("dropped (another inside" in l["text"] for l in list(st.log)[k:])
        clock.advance(S.PAIN_GAP_S)
        quiet_gun(st, clock)   # F478: and past the alert's own clip (a grunt that would wait PAIN_STALE_MS behind it is dropped)
        k = len(st.log)
        st._on_rx(WORD); st._on_rx("$HP,10,0,0,*"); await settle(st)                  # past the gap: grunts again
        assert pains(st, k) and pains(st, k)[0].startswith("pain short"), pains(st, k)
    asyncio.run(go())


# ── review 2026-09-19: the low-health write is HELD (HURT_DEBOUNCE_S), mirroring types.py HURT_DEBOUNCE_MS,
# and a death landing before the hold elapses cancels it outright, exactly as engine.js's office test does ──
def test_a_death_inside_the_debounce_hold_cancels_the_queued_low_health_write():
    """`_on_rx` is synchronous; the debounced write only runs once the event loop gets a turn, at `settle()`.
    So queuing the killing hit BEFORE `settle()` reproduces "the death landed inside the window" without
    needing a real clock -- CONTROL: `_pending_hurt_write` is true the instant the crossing is queued."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        clock.advance(1.0)
        st._on_rx("$HP,45,0,0,*"); await settle(st)                  # armour gone, health full: sync
        clock.advance(1.0)
        n = mark(mgr)
        st._on_rx("$HP,12,0,0,*")                                    # crosses under 15: QUEUED, not yet on the wire
        assert st._pending_hurt_write, "CONTROL: the alert is sitting in its debounce hold"
        assert st.bundle["cues"]["hurt"] not in since(mgr, n), "still held -- nothing on the wire yet"
        st._on_rx("$HP,0,0,0,*")                                     # the killing hit lands inside the hold
        await settle(st)
        assert not st._pending_hurt_write, "death clears the pending flag"
        assert st.bundle["cues"]["hurt"] not in since(mgr, n), "a stray low-health write must not reach a dead gun"
    asyncio.run(go())


def test_f374_a_hit_during_the_hold_restarts_it_and_a_heal_drops_the_line():
    """F375 (engine.js `_onHp`): the low-health line goes out only after HURT_DEBOUNCE_S with no damaging `$HP`.
    The sleeps are recorded, so the restart shows as a second wait of exactly the time the hit moved the end."""
    async def go():
        st, mgr, clock = mk_gain()
        sleeps: list[float] = []
        async def rec(s: float) -> None:
            sleeps.append(round(s, 3))
        st.sleep = rec
        await live(st)
        clock.advance(1.0)
        st._on_rx("$HP,45,0,0,*"); await settle(st)
        clock.advance(1.0)
        n = mark(mgr); sleeps.clear()
        st._on_rx("$HP,12,0,0,*")                                    # crosses under 15: held
        clock.advance(0.3)
        st._on_rx("$HP,8,0,0,*")                                     # the burst goes on: the hold restarts
        await settle(st)
        assert HURT in sleeps and sleeps[sleeps.index(HURT) + 1:][:1] == [0.3], f"the hold, then 0.3 s more for the later hit: {sleeps}"
        assert st.bundle["cues"]["hurt"] in since(mgr, n), "then the line goes out"
        # CONTROL: a heal back over the threshold during the hold drops it
        st2, mgr2, clock2 = mk_gain()
        await live(st2)
        clock2.advance(1.0)
        st2._on_rx("$HP,45,0,0,*"); await settle(st2)
        clock2.advance(1.0)
        n2 = mark(mgr2)
        st2._on_rx("$HP,12,0,0,*")
        st2._on_rx("$HP,30,0,0,*")                                   # healed before the hold ended
        await settle(st2)
        assert st2.bundle["cues"]["hurt"] not in since(mgr2, n2), "no longer critical: no line"
    HURT = S.HURT_DEBOUNCE_S
    asyncio.run(go())


# ======================================================================================================
# F15 -- the host-driven stun (EMP), mirrored from engine.js `_stun` / `_stunRestore` / `_onAmmo`
# ======================================================================================================

def mk_stun(stun=10, **profile):
    clock = StageClock()
    # same clock on both sides (see mk_gain): the fake's ALCD delay must age on the test's own driven time.
    mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1, clock=clock)])
    st = GunStage(mgr, None, sleep=_nosleep, now=clock, voice_verdict_sink=lambda _r: None)
    st.set_profile(stun=stun, **profile)
    return st, mgr, clock


def test_the_stun_expiry_stop_holds_the_next_line_back_play_settle_s():
    """engine.js `_stopStunClip` (F678, bench 2026-11-22: the stop swallowed the "Shields charging" line written right
    behind it): after the stop no `$PLAY` goes for PLAY_SETTLE_S (cues.test.mjs, the same case on the phone)."""
    async def go():
        clock = StageClock()
        mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1, clock=clock)])
        on = {"clock": False}
        async def sleep(s):   # the holds run on the test clock once the setup is done
            if on["clock"] and s > 0:
                clock.advance(s)
        st = GunStage(mgr, None, sleep=sleep, now=clock, voice_verdict_sink=lambda _r: None)
        st.set_profile(stun=1)
        await live(st)
        on["clock"] = True
        st._stun(); await settle(st)
        assert "$PLAY,X17,4,6,,,,,*" in since(mgr, 0), "setup: X17 went out"
        clock.advance(0.5)
        n = mark(mgr)
        st._stun_restore("expired"); await settle(st)
        assert S.PLAYX in since(mgr, n), f"setup: X17 still played, so the expiry stops it: {since(mgr, n)}"
        t_stop = clock.t
        await st.write(["$PLAY,,4,6,N102,,,,*"], "the next line")
        assert "$PLAY,,4,6,N102,,,,*" in since(mgr, n)
        assert clock.t - t_stop >= S.PLAY_SETTLE_S - 1e-9, f"the line went {clock.t - t_stop:.3f} s after the stop"
    asyncio.run(go())


def ammo_writes(mgr, n) -> list[str]:
    return [f for f in since(mgr, n) if f.startswith("$AMMO,")]


def test_an_emp_under_config_stun_disarms_every_slot_extends_on_a_second_word_and_restores_the_live_counts_once():
    """The proven chain: proto-8 $HIR -> the `<8,0>` fn-24 row (compiled ONLY when config.stun is set) -> the node
    writes `$AMMO,<slot>,0,0,1,*` per live slot and restores the LIVE pair (last $ALCD, else the spawn frame's)
    when `config.stun.duration_s` runs out. A second EMP extends and writes nothing; $ALCD is ignored while
    stunned; the restore is written once. CONTROL: without config.stun the same word does nothing and the head
    carries the stock plain-damage cell."""
    async def go():
        st, mgr, clock = mk_stun(stun=10)
        assert st.stun_enabled and st.stun_s == 10.0
        await live(st)
        # F121/A23 + F209: the live table is the `sir_pool` take the node writes behind spawn protection --
        # the head ships the cell disarmed (fn 28).
        #
        # F253 (bench 2026-09-18): the live function is fn 23, NOT fn 24. fn 24 does no damage AND leaves
        # the victim's gun manufacturing a fake $HIR every 5.07 s until the next $SPAWN, so a stunned
        # player was told they were being shot by nobody. fn 23 is the real effect: accuracy 100 -> 0 in
        # the same millisecond, no pool moves, the gun still fires but every shot misses, and it recovers
        # by itself in about 3 s. Tony's name for it is smoke, not stun.
        live_rows = [f for f in st.bundle["sir_pool"][0] if f.startswith("$SIR,8,0,")]
        assert live_rows and live_rows[0].split(",")[4] == "23", (
            f"the <8,0> cell is fn 23 (smoke: accuracy to 0, no pool moves) when stun is on: {live_rows}")
        head = [f for f in st.bundle["head"] if f.startswith("$SIR,8,0,")]
        assert head and head[0].split(",")[4] == "28", f"the head must not arm the EMP cell: {head}"
        spawn = st._spawn_ammo()
        assert set(spawn) == {0, 1}, spawn
        # a shot on slot 0 first, so the restore must use the LIVE pair there and the frame's on slot 1
        st._on_rx("$ALCD,25,100,0,80,0,*")
        clock.advance(1.0)
        n = mark(mgr); k = len(st.log)
        await st.ir("emp"); st.poll(); await settle(st)
        assert ammo_writes(mgr, n) == ["$AMMO,0,0,0,1,*", "$AMMO,1,0,0,1,*"], ammo_writes(mgr, n)
        # engine.js's disarm is followed by STUN_PLAY (`$PLAY,X17,4,6,,,,,*`), the cue on the gun that just went dark,
        # PLAY_SETTLE_S after the zeros (F681; the golden stun traces pin the timing) -- the stage must send it too.
        assert "$PLAY,X17,4,6,,,,,*" in since(mgr, n), f"the disarm must carry the stun cue: {since(mgr, n)}"
        assert st.stunned and st.stunned["until"] == clock.t + 10.0 and st.stunned["ammo"] == {0: [25, 80], 1: spawn[1]}
        assert st.hp == 45, "a stun is not damage"
        assert st.state()["model"]["stunned"]["left_s"] == 10.0
        # $ALCD while stunned: the gun echoing our zero -- ignored, not recorded
        st._on_rx("$ALCD,0,100,0,80,0,*")
        assert st._prev_ammo[0] == 25 and st.ammo == 25 and any("ignored while stunned" in l["text"] for l in list(st.log)[k:])
        # a second EMP mid-window extends, writes nothing
        clock.advance(4.0)
        n = mark(mgr)
        await st.ir("emp"); st.poll(); await settle(st)
        assert ammo_writes(mgr, n) == [] and st.stunned["until"] == clock.t + 10.0
        clock.advance(7.0)                                           # the first window has passed; the extension holds
        st.poll(); await settle(st)
        assert st.stunned
        clock.advance(3.0)
        n = mark(mgr)
        st.poll(); await settle(st)                                  # expiry: the restore, from the snapshot, once
        assert st.stunned is None and ammo_writes(mgr, n) == ["$AMMO,0,25,80,1,*", f"$AMMO,1,{spawn[1][0]},{spawn[1][1]},1,*"], ammo_writes(mgr, n)
        n = mark(mgr)
        for _ in range(3):
            clock.advance(1.0); st.poll(); await settle(st)
        assert ammo_writes(mgr, n) == [], "restored once"
        assert any(l["text"] == "stun over (expired)" for l in st.log)
        # death cancels with NO write
        clock.advance(1.0)
        await st.ir("emp"); st.poll(); await settle(st)
        assert st.stunned
        n = mark(mgr)
        await st.ir("kill"); st.poll(); await settle(st)
        assert not st.alive and st.stunned is None and ammo_writes(mgr, n) == []
        assert any(l["text"] == "stun over (died)" for l in st.log)
        clock.advance(20.0)
        n = mark(mgr); st.poll(); await settle(st)
        assert ammo_writes(mgr, n) == [], "no restore ever lands from a stun death cancelled"
        # CONTROL: no config.stun -> the stock cell, no stun, no write
        c, cm, cclock = mk_stun(stun=None)
        assert not c.stun_enabled and "stun" not in c.config
        await live(c)
        head = [f for f in c.bundle["sir_pool"][0] if f.startswith("$SIR,8,0,")]   # F121 rebuild: the take carries the table
        assert head and head[0].split(",")[4] != "24", f"stock plain-damage cell without config.stun: {head}"
        n = mark(cm)
        await c.ir("emp"); c.poll(); await settle(c)
        assert c.stunned is None and ammo_writes(cm, n) == [] and any("no stun -- this game has no config.stun" in l["text"] for l in c.log)
        # the duration knob: `stun=0` is the {} default (10 s), a number is `{duration_s}`
        d, _, _ = mk_stun(stun=0)
        assert d.config["stun"] == {} and d.stun_s == 10.0
        d.set_profile(stun=3)
        assert d.config["stun"] == {"duration_s": 3} and d.stun_s == 3.0
        try:
            d.set_profile(stun=61); assert False
        except ValueError:
            pass
    asyncio.run(go())


def test_an_emp_perk_word_on_8_1_stuns_for_the_bundles_emp_length_with_no_config_stun():
    """engine.js `_empWord` / `_stun(empMs)` (the EMP perk, 2026-10-24): a `$HIR` on <8,1> in a match whose bundle carries
    `emp` stuns for `emp.duration_s`, whatever `config.stun` says. CONTROL: the same word with no `emp` block, and a
    `<8,0>` word without `config.stun`, stun nobody."""
    async def go():
        st, mgr, clock = mk_stun(stun=None)
        await live(st)
        st.bundle["emp"] = {"cooldown_s": 45, "duration_s": 3}
        st._on_rx("$HIR,0,8,42,2,15,0,0,*"); st.poll(); await settle(st)
        assert st.stunned is None, "CONTROL: <8,0> without config.stun is the Charge Rifle's plain damage"
        tid = int(st.profile["tid"])
        st._on_rx(f"$HIR,0,8,42,{tid},1,0,1,*"); st.poll(); await settle(st)
        assert st.stunned is None, "a teammate's EMP word does not jam (engine.js `_empFriendly`)"
        st._arm_pending = {"at": clock.t, "until": 2000, "shot_ends": False, "off": True, "shield": True}
        st._on_rx("$HIR,0,8,42,2,1,0,1,*"); st.poll(); await settle(st)
        assert st.stunned is None, "spawn protection: no jam"
        st._arm_pending = None
        st._os_protect_until = clock.t + 2.0     # engine.js `pu.protectUntil`: an overshield grant's protection is owed too
        st._on_rx("$HIR,0,8,42,2,1,0,1,*"); st.poll(); await settle(st)
        assert st.stunned is None, "overshield protection: no jam (engine.js `_protectOwedMs`)"
        st._os_protect_until = 0.0
        n = mark(mgr)
        st._on_rx("$HIR,0,8,42,2,1,0,1,*"); st.poll(); await settle(st)
        # 3 s asked, but never shorter than the gun's own fn-23 blind (engine.js `_empStunMs`, SMOKE_MS)
        assert st.stunned and st.stunned["until"] == clock.t + S.SMOKE_MS / 1000, st.stunned
        assert ammo_writes(mgr, n) == ["$AMMO,0,0,0,1,*", "$AMMO,1,0,0,1,*"], ammo_writes(mgr, n)
        clock.advance(S.SMOKE_MS / 1000); st.poll(); await settle(st)
        assert st.stunned is None
        c, _cm, _cc = mk_stun(stun=None)
        await live(c)
        c._on_rx("$HIR,0,8,42,2,1,0,1,*"); c.poll(); await settle(c)
        assert c.stunned is None, "CONTROL: no emp block, no <8,1> row on the guns, no stun"
    asyncio.run(go())


def test_a_stun_before_the_first_shot_of_a_new_life_restores_this_lifes_reserve_not_the_last_ones():
    """Polish review 2026-09-11 (engine.js had the same defect, fixed together): the spawn reset cleared the
    per-slot MAG map but not the RESERVE map, so a stun before any $ALCD of life 2 snapshotted the frame's
    mag with life 1's reserve and the restore wrote that stale pair to the gun."""
    async def go():
        st, mgr, clock = mk_stun(stun=10)
        await live(st)
        spawn = st._spawn_ammo()
        st._on_rx("$ALCD,20,100,0,150,0,*")                          # life 1 fired: live 20/150
        clock.advance(1.0)
        await st.ir("kill"); st.poll(); await settle(st)
        assert not st.alive
        await st.spawn(); await settle(st); st.poll(); await settle(st)   # life 2: the frame's pair is back on the gun
        st._arm_life("test"); await settle(st)   # F209: past spawn protection
        assert st.alive
        # both maps reset on spawn; since #6 polish r1 the spawn's own `$LCD` echo (engine.js LCD case, t5/t6) refills slot 0
        # with THIS life's pair, so the check is that life 1's 20/150 is gone, not that the maps stay empty
        # bug 3a: the spawn's own `$AMMO` rows seed every slot they write, so the maps hold the spawn rows' slots only
        assert st._prev_ammo.get(0) != 20 and st._prev_reserve.get(0) != 150 and set(st._prev_ammo) <= set(spawn), (st._prev_ammo, st._prev_reserve)
        await flush_fake_ammo(st, mgr)   # life 2's own spawn echo must not surface later and stomp the injected shot below
        n = mark(mgr)
        await st.ir("emp"); st.poll(); await settle(st)
        assert st.stunned and st.stunned["ammo"][0] == list(spawn[0]), st.stunned["ammo"]
        clock.advance(10.5); n = mark(mgr); st.poll(); await settle(st)
        w = ammo_writes(mgr, n)
        assert w == [f"$AMMO,0,{spawn[0][0]},{spawn[0][1]},1,*", f"$AMMO,1,{spawn[1][0]},{spawn[1][1]},1,*"], w
        assert not any(",150," in f for f in w), "life 1's reserve never reaches the gun"
        await flush_fake_ammo(st, mgr)   # the first stun/restore round trip must not surface later either
        # CONTROL: a shot in life 2 before the stun makes the live pair the restore (the main test's rule)
        st._on_rx("$ALCD,31,100,0,190,0,*")
        await st.ir("emp"); st.poll(); await settle(st)
        clock.advance(10.5); n = mark(mgr); st.poll(); await settle(st)
        assert "$AMMO,0,31,190,1,*" in ammo_writes(mgr, n)
    asyncio.run(go())


# ======================================================================================================
# F123 (polish review 2026-09-12) -- the rest of the reload takeover, mirrored from engine.js
# ======================================================================================================
def test_the_takeover_is_as_long_as_THIS_weapon_not_a_flat_1_5s():
    """engine.js `_reloadPulled` times the takeover from the ACTIVE slot's catalog `reload_s`, then the
    perk's `reload_mult` on slot 0. The stage hardcoded 1.5 s for every gun and every perk, so the bench
    predicted a deadline the phone would never use -- on the Shotgun (0.4 s per shell) by a factor of
    nearly four, and on a fast_hands AR (0.7 s) by more than two."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading["s"] == 1.4, f"slot 0 is the AR (reload_ms 1400): {st.reloading}"
        # the second slot is its own weapon: the stage's is the Shotgun, whose row is a 0.4 s per-shell chain
        st._end_reload("fired"); st.active_slot = 1
        st.alcd(mag=2, reserve=12, slot=1); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading["s"] == 0.4, f"slot 1 is the Shotgun (reload_ms 400): {st.reloading}"
        # a reload perk shrinks slot 0 only -- compile writes `reload_mult` into slot 0's $WEAP and nowhere else
        st._end_reload("fired")
        st.player["loadout"]["perk"] = "fast_hands"
        st.reload(); await settle(st)
        assert st.reloading["s"] == 0.4, "slot 1 does not get the perk's multiplier"
        st._end_reload("fired"); st.active_slot = 0
        st.reload(); await settle(st)
        assert st.reloading["s"] == 0.7, f"fast_hands halves the AR's 1.4 s: {st.reloading}"
    asyncio.run(go())


def test_a_reload_perk_never_shortens_a_bolt():
    """F587 (brx3 review 2026-10-24): compile (`_ammo`) and ammo.js `_reloadPulled` skip `reload_mult` for a bolt
    (F573 review). The stage multiplied every slot-0 reload, so a Sniper with Fast Hands got a 1.1 s deadline
    against the phone's 2.2 s, and the bench predicted a RELOAD DID NOT TAKE the phone never shows."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.player["loadout"]["weapons"][0] = {"weapon_id": "sniper_rifle"}
        st.player["loadout"]["perk"] = "fast_hands"
        st.alcd(mag=1, reserve=20); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading["s"] == 2.2, f"the bolt keeps its 2.2 s under fast_hands: {st.reloading}"
    asyncio.run(go())


def test_a_new_life_and_the_end_of_the_match_clear_the_whole_takeover_not_just_the_bar():
    """engine.js clears `reloading`, `_reloadOutcome` AND `held` at `_afterSpawn`/`_revive` (~1170),
    `_endLocal` (~1599) and on PANIC. The stage cleared only `reloading`, so the last life's VERDICT
    ("reload did NOT take") stayed on the page to be read as this life's, and a button pressed before a
    death stayed down forever."""
    async def go():
        for finish in ("revive", "end", "panic"):
            st, mgr, clock = mk_reload()
            await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
            clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
            st.alcd(mag=10, reserve=20); await settle(st)
            st._on_rx("$BUT,2,1,*")                      # a pull, still held: `held` carries the press
            assert st.reloading and st.held, (st.reloading, st.held)
            st._end_reload("timeout")
            assert st.reload_outcome and st.reload_outcome["ok"] is False, "the life ends on a failed reload"
            if finish == "revive":
                await st.ir("kill"); st.poll(); await settle(st)
                # `_death` already clears all three; the clear in `_afterSpawn`/`_revive` is the phone's
                # BACKSTOP for anything that lands while you are down, so put something there to be cleared.
                st.reloading = {"at": st.now(), "s": 1.4, "slot": 0, "from": 0, "cap": 30, "mag": 0,
                                "last_gain_at": st.now(), "released_at": None}
                st.reload_outcome = {"ok": False, "why": "timeout"}; st.held = {2: st.now()}
                await st.revive(); await settle(st)
            else:
                await getattr(st, finish)(); await settle(st)
            assert st.reloading is None, finish
            assert st.reload_outcome is None, f"{finish}: last life's verdict survived into the next"
            assert st.held == {}, f"{finish}: a button was left down across it"
    asyncio.run(go())


def test_a_ble_drop_ends_the_takeover_because_no_echo_can_ever_arrive():
    """engine.js `onBleDropped` (~384) calls `_endReload('dropped')`: with no link there is no `$ALCD` to
    reconcile against, so a bar left running is fiction -- the exact F123 symptom. Both of `poll()`'s
    drop branches must do it (the manager reporting the link down, and `get_events` raising)."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading
        mgr.drop("stage")
        assert st.poll() == [] and st.connected is False
        assert st.reloading is None, "a takeover cannot outlive the link it would be confirmed on"
        assert st.reload_outcome and st.reload_outcome["why"] == "dropped", st.reload_outcome
        assert st.reload_outcome["ok"] is False, "nothing was gained: the verdict must not read as a success"
        # the other branch: `get_events` itself raises
        st2, mgr2, _c2 = mk_reload()
        await st2.connect(GUN); await st2.arm(); await st2.spawn(); await settle(st2)
        _c2.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (SR23)
        st2.alcd(mag=10, reserve=20); await settle(st2)
        st2.reload(); await settle(st2)
        def boom(*a, **k):
            raise RuntimeError("link lost")
        mgr2.get_events = boom
        assert st2.poll() == [] and st2.connected is False
        assert st2.reloading is None and st2.reload_outcome["why"] == "dropped", st2.reload_outcome
    asyncio.run(go())


def test_a_stunned_gun_refuses_the_pull_and_takes_it_again_once_the_stun_is_over():
    """engine.js `_reloadPulled`: a stunned gun is disarmed and `_on_ammo` drops every $ALCD in the window,
    so a takeover started there could only ever book `ok:false` on a reload nobody asked the gun for.
    CONTROL: the same pull takes the moment the stun expires."""
    async def go():
        st, mgr, clock = mk_reload()
        st.load_config({**st.config, "stun": {"duration_s": 2}}, source="test")
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        await st.ir("emp"); st.poll(); await settle(st)
        assert st.stunned, "fixture: the EMP word must actually stun this game"
        st.reload(); await settle(st)
        assert st.reloading is None, "a stunned gun takes no reload"
        assert any("stunned" in l["text"] for l in st.log if "reload pull ignored" in l["text"])
        clock.advance(2.5); st.poll(); await settle(st)
        assert not st.stunned, "fixture: the stun expired"
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading, "the same pull takes once the gun is back"
    asyncio.run(go())


def test_a_chain_that_loaded_then_fired_books_what_it_LOADED():
    """engine.js `_onAmmo`: `_endReload('fired')` runs BEFORE `mag` is overwritten with the post-shot count.
    Overwriting first made a shotgun chain that loaded 1 -> 3 and then fired read `gained: 0, ok: false` --
    the false verdict F123 exists to prevent. CONTROL: a reload that gained nothing still books ok:false."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=1, reserve=20); await settle(st)
        st.reload(); await settle(st)
        st.alcd(mag=2, reserve=19); st.alcd(mag=3, reserve=18)      # two shells of a chain
        assert st.reloading and st.reloading["mag"] == 3
        st.alcd(mag=2, reserve=18)                                   # …and the player fires
        assert st.reloading is None
        o = st.reload_outcome
        assert (o["ok"], o["from"], o["to"], o["gained"], o["why"]) == (True, 1, 3, 2, "fired"), o
        # CONTROL: a pull the gun never fed, ended by a shot, is still a failure
        st.reload(); await settle(st)
        st.alcd(mag=1, reserve=18)
        assert st.reload_outcome["ok"] is False and st.reload_outcome["gained"] == 0, st.reload_outcome
    asyncio.run(go())


def test_alt_during_reload_swaps_at_once_and_ends_the_takeover():
    """The phone owns ALT even while the gun reloads."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload(); await settle(st)
        assert st.reloading and st._slot_count() == 2
        st._on_rx("$BUT,1,1,*")
        assert st.reloading is None and st.switching
        assert st.reload_outcome["why"] == "swapped"
        assert st.active_slot == 1 and st._last_loadout == 1
        clock.advance(0.2)
        st.alcd(mag=6, reserve=12, slot=1)
        assert st.switching and st.last_switch_s is None
        st._on_rx("$BUT,1,1,*")
        assert st.switching["to"] == 0 and st.active_slot == 0
        clock.advance(st._swap_window_s() + 0.1); st.poll(); await settle(st)
        assert st.switching and st._bind_due and st._bind_due.get("reload_wait"), "bench 2026-11-29: the bind waits for the gun's reload"
        st.alcd(mag=11, reserve=19); await settle(st)   # the gun's refill of slot 0 ends the wait, and the bind goes
        clock.advance(S.GUN_SPAWN_AIR_S + 0.01); st.poll(); await settle(st)   # Tony 2026-11-09: the gun reads the bind one air time after it leaves
        assert st.switching is None and st.active_slot == 0
    asyncio.run(go())


def test_an_unbound_slot_round_keeps_the_bound_slot_and_next_alt_target():
    """A mismatched round books its slot and never chooses the next ALT target."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._prev_ammo[1] = 6
        st._on_rx("$ALCD,5,100,1,12,0,*")
        assert st.active_slot == 0 and st._last_loadout == 0
        assert st._prev_ammo[1] == 5 and st._prev_reserve[1] == 12
        assert any("gun fired slot 1, bound 0" in row["text"] for row in st.log)
        st._on_rx("$BUT,1,1,*")
        assert st.switching and st.switching["to"] == 1
    asyncio.run(go())


def test_alt_from_a_heavy_uses_the_last_loadout_slot():
    """ALT leaves a heavy for the other loadout slot."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st._last_loadout = 1
        st.active_slot = 2
        st._on_rx("$BUT,1,1,*")
        assert st.switching["from"] == 2 and st.switching["to"] == 0
        assert st.active_slot == 0 and st._last_loadout == 0
        st._prev_ammo[1] = 10
        st._on_rx("$ALCD,10,20,1,0,0,*")
        assert st.active_slot == 0 and st._last_loadout == 0
        clock.advance(st._swap_window_s() + 0.1); st.poll(); await settle(st)
        assert st.active_slot == 0 and st._last_loadout == 0
    asyncio.run(go())


def test_f394_an_immediate_swap_shows_the_new_slots_own_counts():
    """ALT immediately shows the target slot's own counts without a gun report."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.poll(); await settle(st)   # the spawn's `$LCD` echo lands now, as on a real link, not after the ALT below
        st.alcd(mag=10, reserve=20); await settle(st)
        want = list(st._live_ammo()[1])
        assert want != [10, 20], want   # CONTROL: the two slots differ, or the check proves nothing
        st._on_rx("$BUT,1,1,*")
        assert st.active_slot == 1 and [st.ammo, st.reserve] == want, (st.active_slot, st.ammo, st.reserve, want)
    asyncio.run(go())


def test_f394_the_echo_of_a_slot_not_on_the_trigger_never_reaches_the_screen():
    """engine.js `_onAmmo`: the node's write to the other slot (a switch-back resend, a restore) comes back as that
    slot's $ALCD. It is bookkeeping: it must not change the number or move `active_slot`. A real shot on the bound slot updates its counts while the swap window remains open."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._acct_wrote(1, 5, 9)
        st._on_rx("$ALCD,5,100,1,9,0,*")      # the restore landing on slot 1
        assert st.active_slot == 0 and [st.ammo, st.reserve] == [10, 20], (st.active_slot, st.ammo, st.reserve)
        st._acct_wrote(1, 5, 9)
        st._on_rx("$BUT,1,1,*")               # ALT to slot 1, then a real round out of it inside the window
        st._on_rx("$ALCD,4,100,1,9,0,*")
        assert st.switching and st.active_slot == 1 and st.ammo == 4, (st.switching, st.active_slot, st.ammo)
    asyncio.run(go())


# ---- Bug 3, the echo family (brx1's frame captures, 2026-10-02, Tactix-9498, v4.32): a real gun echoes EVERY `$AMMO` row
# of a head or spawn burst as its own `$ALCD`, with that row's slot token (`$ALCD,8,100,0,24,0`, `$ALCD,1,100,4,0,0`,
# `$ALCD,2,100,2,1,0` after a spawn). ammo.js `onAmmo`: the echo of the node's own write moves nothing. ----

def test_bug3a_spawn_echoes_leave_the_trigger_and_last_loadout_on_slot_0():
    """ammo.js `onAmmo` (bug 3a): the fake gun echoes each spawn `$AMMO` row, as brx1's capture shows a real gun does.
    The echo leaves the trigger and last loadout on slot 0. The first ALT goes to slot 1."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        assert (st.active_slot, st._last_loadout) == (0, 0), (st.active_slot, st._last_loadout)
        st._on_rx("$BUT,0,1,*"); st._on_rx("$BUT,0,0,*")   # F445 (3d07b60f): the gun takes ALT only after a pull this life
        st._on_rx("$BUT,1,1,*")
        assert st.switching and st.switching["to"] == 1, st.switching
    asyncio.run(go())


def test_bug3a_an_lcd_books_its_own_slot_token_and_never_moves_the_trigger():
    """engine.js `feedFrame` LCD (bug 3a): `$LCD,hp,armor,shield,SLOT,mag,res` books on its own slot token, never on
    `active_slot`, and a report never moves the trigger (the F416 spawn check reads `active_slot` as the node's view)."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(st.ACC_ECHO_S + 0.1); st.poll(); await settle(st)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._on_rx("$LCD,45,70,0,1,4,20,*")
        assert st.active_slot == 0 and [st.ammo, st.reserve] == [10, 20], (st.active_slot, st.ammo, st.reserve)
        assert list(st._live_ammo()[1]) == [4, 20], st._live_ammo()
        st._on_rx("$LCD,45,70,0,0,9,20,*")   # CONTROL: a slot-0 `$LCD` still books on the trigger slot
        assert [st.ammo, st.reserve] == [9, 20], (st.ammo, st.reserve)
    asyncio.run(go())


def test_swap_timer_waits_for_the_release_of_a_live_pull_plus_the_fired_slots_tok15():
    """engine.js `_gunSwapReadyAt` (Tony 2026-11-09, option 1: the gun's rule): SWITCHING stays up until the gun can fire the
    target, so a burst held through ALT counts the gun's rebind delay from its release (swap-timer.test.mjs, held burst)."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st.alcd(mag=10, reserve=20); await settle(st)
        tok15 = st._alt_lock_s(0)
        st._on_rx("$BUT,0,1,*"); clock.advance(0.05)
        st._on_rx("$ALCD,9,100,0,20,0,*")          # a round: the pull is live
        clock.advance(0.15); st._on_rx("$BUT,1,1,*"); st._on_rx("$BUT,1,0,*")
        assert st.switching and st.switching["to"] == 1
        clock.advance(0.5); st.poll(); await settle(st)
        assert abs(st._swap_window_s() - (0.5 + tok15)) < 1e-6, "held: the delay counts from now"
        st._on_rx("$BUT,0,0,*")                      # the release, 0.5 s after the ALT
        clock.advance(st._alt_lock_s(1) - 0.5 + 0.01); st.poll(); await settle(st)   # the bind goes out at its due time
        clock.advance(tok15 - st._alt_lock_s(1) + 0.5 - 0.02); st.poll(); await settle(st)
        assert st.switching, "the release plus the AR's tok15 has not passed"
        clock.advance(0.02); st.poll(); await settle(st)
        assert st.switching is None
        assert abs(st.last_switch_s - (0.5 + tok15 + 0.01)) < 0.002, st.last_switch_s
    asyncio.run(go())


def test_swap_bind_goes_out_when_due_not_at_the_next_poll():
    """ammo.js `bindWake` (bench 2026-11-14: the bind waited for the next 250 ms tick, +4..+251 ms late): the stage writes the
    swap's bind on its own timer at ALT plus the target's tok15, with no poll in between."""
    async def go():
        clock = StageClock()
        mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1, clock=clock)])
        on = {"clock": False}
        async def sleep(s):   # the swap's timer runs on the test clock once the setup is done
            if on["clock"] and s > 0:
                clock.advance(s)
        st = GunStage(mgr, None, sleep=sleep, now=clock, voice_verdict_sink=lambda _r: None)
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st.alcd(mag=10, reserve=20); await settle(st)
        on["clock"] = True
        t0 = clock.t
        st._on_rx("$BUT,1,1,*"); st._on_rx("$BUT,1,0,*")
        assert st.switching and st.switching["to"] == 1
        await settle(st)
        assert st._bind_due is None, "the bind went out on its own timer"
        assert st._bmap_sent == 1, st._bmap_sent
        assert abs(clock.t - t0 - st._alt_lock_s(1)) < 1e-6, clock.t - t0
    asyncio.run(go())


def test_echoes_and_rounds_leave_the_swap_window_open_until_its_deadline():
    """Only the swap clock closes SWITCHING, regardless of ammo reports."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._acct_wrote(1, 6, 24)
        st._on_rx("$BUT,1,1,*")
        clock.advance(0.05)
        st._on_rx("$ALCD,6,100,1,24,0,*")
        assert st.switching and st.last_switch_s is None and st.active_slot == 1
        clock.advance(0.1)
        st._on_rx("$ALCD,5,100,1,24,0,*")
        assert st.switching and st.last_switch_s is None and st.active_slot == 1
        clock.advance(st._swap_window_s()); st.poll(); await settle(st)
        clock.advance(S.GUN_SPAWN_AIR_S + 0.01); st.poll(); await settle(st)   # Tony 2026-11-09: the gun reads the bind one air time after it leaves
        assert st.switching is None and st.last_switch_s is not None
    asyncio.run(go())


def test_an_old_slot_round_does_not_prevent_a_second_alt():
    """A second ALT retargets the pending bind after an in-flight round."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._on_rx("$BUT,1,1,*")
        st.alcd(mag=9, reserve=20, slot=0)
        assert st.active_slot == 1 and st._last_loadout == 1
        clock.advance(0.2)
        st._on_rx("$BUT,1,1,*")
        assert st.switching and st.switching["to"] == 0
        assert st.active_slot == 0 and st._bind_due["slot"] == 0
    asyncio.run(go())


# ---- Bug 3 echo family r1 (polish round 1, 2026-10-04) ----

def test_bug3_r1_h1_an_ammo_only_window_books_a_rise_and_a_weap_window_drops_the_reset():
    """ammo.js `acctAmmo` (bug 3 r1 H1): only a write that carried a `$WEAP` has a reset echo above the written count.
    In an `$AMMO`-only window (a lost restore echo), a refill above it is the gun's own news; CONTROL: a `$WEAP`-bearing
    window still drops the reset."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=20, reserve=160); await settle(st)
        st._acct_wrote(0, 30, 160); st._prev_ammo[0] = 30          # a restore of 30 whose echo is lost
        clock.advance(0.1); st._on_rx("$ALCD,32,100,0,160,0,*")     # the reload completes
        assert st.ammo == 32 and not st._acct_echoing(0), (st.ammo, st._shot_acct[0])
        for m in (31, 30, 29):
            clock.advance(0.1); st._on_rx(f"$ALCD,{m},100,0,160,0,*")
        assert st.ammo == 29 and st._acct_live(0) == 29
        st._acct_wrote(0, 6, None, weap=True)                         # CONTROL: `$WEAP` + `$AMMO,0,6`
        st._on_rx("$ALCD,32,100,0,160,0,*")
        assert st.ammo == 6, st.ammo
    asyncio.run(go())


def test_bug3_r1_m2_echoes_that_land_during_the_revive_write_are_bookkeeping():
    """stage.py `revive`/`spawn` (bug 3 r1 M2): at the bench the gun's echoes arrive WHILE the stage awaits the burst.
    The windows open before the await (as the head already does), so those echoes never move the trigger or book a
    drop against the last life's counts."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=10, reserve=20); await settle(st)
        real = st.write
        async def write(frames, why, *a, **k):
            await real(frames, why, *a, **k)
            if why.startswith("revive"):
                for f in frames:
                    t = f.split(",")
                    if t[0] == "$AMMO":
                        st._on_rx(f"$ALCD,{t[2]},100,{t[1]},{t[3]},0,*")   # the echo, inside the await
                seen.append((st.active_slot, st._last_loadout))
        seen = []
        st.write = write
        await st.revive(); await settle(st)
        assert seen == [(0, 0)], f"an echo inside the await moved the trigger: {seen}"
        assert (st.active_slot, st._last_loadout) == (0, 0), (st.active_slot, st._last_loadout)
        assert not st._acct_echoing(0) and not st._acct_echoing(1), "the echoes that landed answered the windows"
        assert st._prev_ammo.get(0) != 10, st._prev_ammo
    asyncio.run(go())


# ---- Bug 3 echo family r2 (the final review round, 2026-10-04) ----

def test_bug3_r2_m1_a_write_that_never_left_does_not_restart_the_echo_window():
    """stage.py `_write_ammo` (bug 3 r2 M1): `write()` returns normally while the link is down, so the window may
    restart only when the write was DELIVERED; a prompt reconnect must not find a stale window open."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st._acct_wrote(0, 30, 160)
        clock.advance(st.ACC_ECHO_S + 0.1)
        st.connected = False
        await st._write_ammo(["$AMMO,0,30,160,1,*"], "restore while the link is down")
        assert st._acct_echoing(0) is False, st._shot_acct[0]
    asyncio.run(go())


def test_bug3_r2_m2_a_report_after_expiry_retires_the_pending_echo():
    """ammo.js `acctAmmo` (bug 3 r2 M2): a report after the window expired retires its pending echo, so a late
    completion of the old write cannot reopen it. CONTROL: a completion from a write that no longer owns the window
    (a newer write on the slot) leaves the newer window's clock alone."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        await flush_fake_ammo(st, mgr)
        st.alcd(mag=31, reserve=160); await settle(st)
        st._acct_wrote(0, 30, 160)
        clock.advance(st.ACC_ECHO_S + 0.1)
        st._on_rx("$ALCD,29,100,0,160,0,*")
        st._restamp_echoes(["$AMMO,0,30,160,1,*"])
        assert st._acct_echoing(0) is False, st._shot_acct[0]
        st._acct_wrote(0, 20, 160)
        gens = st._echo_gens(["$AMMO,0,20,160,1,*"])   # taken when that write is called, as `_write_ammo` does
        st._acct_wrote(0, 18, 160)               # a newer write takes the window
        until = st._shot_acct[0]["echo_until"]
        clock.advance(0.3)
        st._restamp_echoes(["$AMMO,0,20,160,1,*"], gens)
        assert st._shot_acct[0]["echo_until"] == until
    asyncio.run(go())


def test_f393_poison_damage_ignores_the_audio_gate_but_its_sound_waits():
    """engine.js `_poisonStrike`: `$LIFE` is gameplay; a poison `$PLAY` waits behind must-hear audio. The stage models
    only the hill callout of that audio (it has no gun cue or announcer queue), so that is the gate it proves."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        p = {"per": 4, "by": {"num": 3, "team": 2}, "ticks": 0}
        st._hill_busy_until = clock() + 5
        before = mark(mgr)
        st._poison_strike(p, clock()); await settle(st)
        sent = since(mgr, before)
        assert any(f.startswith("$LIFE,") and "-" in f for f in sent), sent
        assert not any(f.startswith("$PLAY") for f in sent), sent
        st._hill_busy_until = 0
        quiet_gun(st, clock)                                          # F478: the tick sound also waits for a quiet gun
        before = mark(mgr)
        st._poison_strike(p, clock()); await settle(st)
        assert any(f.startswith("$PLAY") for f in since(mgr, before)), since(mgr, before)
    asyncio.run(go())


def test_a_ble_drop_also_lets_go_of_every_button():
    """engine.js `onBleDropped` clears `held`: `_on_button` keeps the FIRST edge, so a press whose release
    never arrived before the drop would read as held for the rest of the life. The reconnect does not reset
    buttons either, so it stays empty until a real press."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)                            # past the gun's spawn wait (SR23)
        st.alcd(mag=10, reserve=20); await settle(st)
        st._on_rx("$BUT,2,1,*")                                      # pressed, never released
        assert st.held and st.reloading
        mgr.drop("stage")
        assert st.poll() == [] and st.connected is False
        assert st.held == {} and st.switching is None, st.held
        assert st.state()["model"]["held"] == {}
        st.connected = True                     # the page relinks; nothing on the way back re-presses a button
        st.poll(); await settle(st)
        assert st.held == {}, "a relink does not invent a press either"
    asyncio.run(go())


def test_the_published_takeover_goes_null_all_at_once_past_the_deadline():
    """engine.js `state()` gates `reloading`/`reloadMs`/`reloadTotalMs`/`reloadGained`/`reloadOverrun` on one
    `reloadingMs()`, so between the deadline and the tick that books the timeout a reader can never see a
    live elapsed beside `reloading: false`. The stage publishes one object, so it is null or whole."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload(); await settle(st)
        v = st.state()["model"]["reloading"]
        assert v and v["elapsed_s"] == 0 and v["overrun"] is False, v
        clock.advance(st.reloading["s"] + 0.05)                      # past nominal, inside the deadline
        v = st.state()["model"]["reloading"]
        assert v and v["overrun"] is True, v
        clock.advance(st._reload_deadline() - clock.t + 0.01)        # past the deadline, before any tick
        assert st.reloading is not None, "the model still holds it: only the tick books the timeout"
        assert st.state()["model"]["reloading"] is None, "but nothing stale is published under it"
        # the gun stopped feeding: the poll drains frames before its tick (Codex pass 2026-11-07), so the fake's refill must not land
        mgr.get_events = lambda *_a, **_k: {"events": []}   # type: ignore[method-assign]
        st.poll(); await settle(st)
        assert st.reloading is None and st.reload_outcome["why"] == "timeout"
    asyncio.run(go())


def test_alt_on_a_stunned_gun_is_a_swap_and_the_next_press_after_the_stun_swaps_back():
    """ALT changes the slot while a stun keeps both magazines disarmed."""
    async def go():
        st, mgr, clock = mk_reload()
        st.load_config({**st.config, "stun": {"duration_s": 2}}, source="test")
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.alcd(mag=10, reserve=20); await settle(st)
        assert st._slot_count() == 2, "fixture: two weapons, so ALT is a swap and not a reload"
        await st.ir("emp"); st.poll(); await settle(st)
        assert st.stunned, "fixture: the EMP word must actually stun this game"
        st._on_rx("$BUT,1,1,*")
        assert st.switching and st.switching["to"] == 1, "a stunned gun swaps"
        clock.advance(st._switch_window_s() + 0.1); st.poll(); await settle(st)
        assert st.active_slot == 1, "the phone keeps the selected slot"
        clock.advance(2.5); st.poll(); await settle(st)
        assert not st.stunned, "fixture: the stun expired"
        st._on_rx("$BUT,1,1,*")
        assert st.switching and st.switching["to"] == 0, "the next press swaps back"
    asyncio.run(go())


def test_the_reload_watchdog_hands_the_deadline_to_poll_instead_of_busy_spinning():
    """The anti-spin guard was ONE-SIDED: it returned only when the clock had not moved at all, which is the
    hand-driven stage every test above builds. `test_stage.py` `mk_stage()` builds the other kind -- a no-op
    `sleep` beside the REAL `time.monotonic` -- so every pass of the `while True` saw a moved clock, re-armed
    and spun at 100% CPU to the wall-clock deadline (2.1 s for the AR, and a chain pushing `last_gain_at`
    moves it as it goes). No `mk_stage()` test pulls the handle yet, so this is the crash class, not a live bug.
    CONTROL: the deadline still lands -- `poll()` books it, the way engine.js `_reloadTick` does."""
    async def go():
        mgr = FakeConnectionManager([FakeTagger(GUN, "FAKE-STAGE", team=1)])
        st = GunStage(mgr, None, sleep=_nosleep, voice_verdict_sink=lambda _r: None)   # no-op sleep, REAL clock
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st._gun_spawn_at -= S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S   # a real clock: the spawn was one gun spawn wait ago (SR23), so the lever works
        st.alcd(mag=10, reserve=20); await settle(st)
        st.reload()
        assert st.reloading, "fixture: the pull took, so there IS a watchdog that could spin"
        assert st._reload_deadline() - st.now() > 1.5, "fixture: the deadline is far enough away to measure a spin"
        t0 = time.monotonic()
        await asyncio.wait_for(settle(st), 5)          # a true hang fails here rather than wedging the suite
        spent = time.monotonic() - t0
        assert spent < 0.5, f"the watchdog spun {spent:.2f}s to the wall-clock deadline instead of handing it to poll()"
        assert st.reloading, "and it booked nothing on the way out -- the takeover is still the gun's to end"
        # CONTROL: the deadline is not lost, it is just `poll()`'s now
        st.reloading["at"] -= 10.0; st.reloading["last_gain_at"] -= 10.0
        st.poll(); await asyncio.wait_for(settle(st), 5)
        assert st.reloading is None and st.reload_outcome["why"] == "timeout", st.reload_outcome
    asyncio.run(go())


# ---------------------------------------------------------------------------- #
# 2026-09-12 doc-rot review: a MECHANICAL coverage floor under the tests above.
#
# Every test in this file is a hand-written pairing of one engine.js behaviour with its GunStage
# counterpart, which means the file can only ever assert what somebody remembered to port. The gap it
# leaves is the one that actually bites: a NEW method lands in `app/src/engine.js`, the stage never
# grows one, and the operator signs off a bench run against a stage that does not model it (2026-09-07:
# seven of nine defects in one night were exactly that).
#
# So: parse both class bodies, and pin the set of engine methods with NO same-named stage counterpart.
# A new name appearing in that set fails this test and forces a decision — port it to the stage, or add
# it below with a reason. Most of the pinned set is deliberately node-only: transport (`onMcMessage`,
# `setWsState`), persistence (`_save`, `_load`), HUD/browser surface (`openBriefing`, `loadoutView`) and
# MC-pushed facts the stage has no MC for. Game RULES are what must not appear here.
# ---------------------------------------------------------------------------- #
import pathlib as _pathlib
import re as _re
from _stage import (
    _nosleep, BLUE_TO_RED, CAPTURED, feed, GUN, hill_audio, in_play, install_levels_readout, LOST, mark,
    hill_mode, mk_hill, mk_point, NEUTRAL_TO_BLUE, PLAYX, run_clock, settle, since, StageClock, TICK, tx)

_REPO = _pathlib.Path(__file__).resolve().parents[2]
_ENGINE_JS = _REPO / "app" / "src" / "engine.js"
_STAGE_PY = _REPO / "mcp" / "brx_mcp" / "stage" / "stage.py"


def _strip_comments(src: str) -> str:
    """`src` with `//` and `#` line comments blanked out, so a guard reads CODE and not prose.

    This repo keeps re-learning one fault: a guard that reads text will eventually be satisfied, or
    defeated, by somebody's DESCRIPTION of the behaviour instead of the behaviour. It has happened here
    with a heading check, with a screenshot manifest, and with the string-presence assertion in
    `test_f206_...` that could not see an ordering at all. The order guard below inherited the same fault
    one rung up: its markers matched inside comments, so the engine lane had to avoid writing a marker
    verbatim while EXPLAINING it, or a correct code order would have gone red. A guard that people must
    write around is worse than no guard, because it looks like cover.

    Quote-aware, so a `//` inside a string or a `#` inside one survives: enough for two small function
    bodies, and deliberately not a parser. It does not track a template literal or a triple-quoted string
    across a line break; neither body has one, and `_fn_body` fails loudly if either moves."""
    out = []
    for line in src.split("\n"):
        quote = None
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = None
            elif ch in "'\"`":
                quote = ch
            elif ch == "#" or (ch == "/" and line[i + 1:i + 2] == "/"):
                cut = i
                break
            i += 1
        out.append(line[:cut])
    return "\n".join(out)


def _fn_body(src: str, start: str, end: str) -> str:
    """One function's CODE, from its signature line to `end`, with comments stripped. Raises if it moved.

    Used to assert the ORDER of two steps inside one function. A search over the whole file would happily
    match the same two markers in two unrelated places and call it an ordering; a search that kept the
    comments would match a marker in a sentence about the marker (see `_strip_comments`)."""
    i = src.index(start)
    j = src.index(end, i + len(start))
    return _strip_comments(src[i:j])
_JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "do", "else", "return", "constructor",
                "function", "try"}


# `^  ` is exactly the class-body indent ONCE THE CALLER SLICES TO THE CLASS BODY (below): `\s*` anywhere
# before the name would swallow deeper indentation and pull local function calls (`      paint(next,
# ...)`) in as methods, and without the slice it would also pull in the two MODULE-level functions above
# the class (`handoverPool`, `toks`) that happen to share this file's two-space indent for their own
# statements. A `get`/`set` prefix must be followed by real whitespace, or `setReady(` parses as `set` +
# `Ready`. The generator star is non-capturing: it is never read, only the name at group 1 is.
_METHOD = _re.compile(r"^  (?:static\s+)?(?:async\s+)?(?:(?:get|set)\s+)?(?:\*\s*)?(\w+)\s*\(", _re.M)

_CLASS_DECL = _re.compile(r"^(?:export\s+)?class\s+Engine\s*\{", _re.M)

# Engine split (a), 2026-10-04: the relink reconcile moved out of the Engine class into `Reconcile`. The scan reads it too,
# with an `rc.` prefix so a name the two classes share (`tick`, `clear`) cannot hide behind an Engine or stage method.
_RECONCILE_JS = _pathlib.Path(__file__).resolve().parents[2] / "app" / "src" / "reconcile.js"
_RECONCILE_CLASS_DECL = _re.compile(r"^(?:export\s+)?class\s+Reconcile\s*\{", _re.M)


def _reconcile_methods() -> set[str]:
    """`rc.<name>` for every `Reconcile` method and accessor in reconcile.js."""
    text = _RECONCILE_JS.read_text(encoding="utf-8")
    decl = _RECONCILE_CLASS_DECL.search(text)
    assert decl, f"no `class Reconcile {{` declaration found in {_RECONCILE_JS}"
    body = text[decl.start():]
    closes = list(_re.finditer(r"^\}$", body, _re.M))
    if closes:
        body = body[:closes[0].end()]
    names = {m.group(1) for m in _METHOD.finditer(body)} - _JS_KEYWORDS - {"constructor"}
    assert len(names) >= 5, f"only {len(names)} reconcile.js names parsed: the slice is wrong, not the file"
    return {f"rc.{n}" for n in names}


# Engine split (b), 2026-10-04: app/src/ammo.js (`Ammo`) holds the ammo, reload and ALT code that was engine.js's, read the
# same way with an `am.` prefix. Its names are the engine's old ones without the leading underscore (`_acctLive` is now
# `am.acctLive`), while GunStage kept the engine's old names in snake case (`_acct_live`), so the snake rule cannot pair
# them. `_AMMO_PAIRS` pairs every module name the stage mirrors with its GunStage method, by hand, and
# `test_every_ammo_pair_is_real` keeps each pair truthful: both halves must exist.
_AMMO_JS = _pathlib.Path(__file__).resolve().parents[2] / "app" / "src" / "ammo.js"
_AMMO_CLASS_DECL = _re.compile(r"^(?:export\s+)?class\s+Ammo\s*\{", _re.M)
_AMMO_PAIRS = {
    # F665: the swing timed from its slot-4 `$ALCD` after a melee press (the melee not-ready sound reads its cooldown)
    "am._meleeSwing": "_melee_swing",
    # the F259 magazine account
    "am.acctLive": "_acct_live", "am.acctOutstanding": "_acct_outstanding", "am.acctEchoing": "_acct_echoing",
    "am.acctWrote": "_acct_wrote", "am.acctUnwrite": "_acct_unwrite", "am.acctPress": "_acct_press", "am.acctAmmo": "_acct_ammo", "am._acctSpent": "_acct_spent",
    # the counts per slot and the HUD's ammo block
    "am.liveAmmo": "_live_ammo", "am.spawnAmmo": "_spawn_ammo", "am.ammoBySlot": "_ammo_by_slot",
    "am.publish": "_publish_ammo", "am.showSlot": "_show_slot_ammo",
    # heat: the mechanic (the display, `am.overheatOnHud`, is pinned below)
    "am.heatBlocksFire": "_heat_blocks_fire",
    # the reload takeover (F123)
    "am.reloadPulled": "_reload_pulled", "am.reloadDeadline": "_reload_deadline", "am.endReload": "_end_reload",
    "am.reloadTick": "_reload_tick", "am.autoReload": "_auto_reload", "am.softReloadNeeded": "_soft_reload_needed", "am.leverGoesElsewhere": "_lever_goes_elsewhere", "am.gunReloadsOther": "_gun_reloads_other",
    "am.leverUndoGain": "_lever_undo_gain", "am.reloadHoldAt": "_reload_hold_at", "am.reloadMsOf": "_reload_s",   # review 2026-11-06: `_reload_s(slot)` takes the slot
    # bench 2026-11-29 (step 25): a bind to another slot waits for the gun's own reload
    # brx-desk-swap follow-up 2: one lever note (`gunLever`), its undo half and its wait half
    "am.noteGunLever": "_note_gun_lever", "am.leverPart": "_lever_part", "am.endLever": "_end_lever",
    "am.leverUndoNote": "_lever_undo_note", "am.leverWaitNote": "_lever_wait_note",
    "am.gunReloadHolds": "_gun_reload_holds", "am.waitForGunReload": "_wait_for_gun_reload",
    "am.gunReloadEnded": "_gun_reload_ended", "am.bindWhenGunReady": "_bind_when_gun_ready",
    # the ALT swap: the stage's window is in seconds (`_switch_window_s`), the same rule
    "am.altPressed": "_alt_pressed", "am.altCycle": "_alt_cycle", "am.nextAltSlot": "_next_alt_slot",
    "am.switchTick": "_switch_tick", "am.heatNow": "_heat_now", "am.heatCools": "_heat_cools", "am.leverVents": "_lever_vents", "am.heatVents": "_heat_vents", "am.ventLocked": "_vent_locked", "am.reloadReleased": "_reload_released", "am.reloadUnreleased": "_reload_unreleased", "am.softWake": "_reload_watchdog", "am.bindIfDue": "_bind_if_due", "am.bindWake": "_bind_wake", "am.switchWindowMs": "_switch_window_s", "am.altLockMs": "_alt_lock_s", "am.swapWindowMs": "_swap_window_s", "am.noteDisarm": "_note_disarm",
    # one ammo report, and the RELOAD nag
    "am.onAmmo": "_on_ammo", "am.dryPull": "_dry_pull", "am.fireFirstShown": "_fire_first_shown",
    # bug 3a (brx1's captures, 2026-10-02): every write's `$AMMO` rows open their echo windows; a new life keeps an open one
    "am.acctWroteRows": "_acct_wrote_rows", "am.holdEchoes": "_hold_echoes", "am.forgetCounts": "_forget_counts",
    # bug 3 r1 M1: the window restarts when the write lands
    "am.restampEchoes": "_restamp_echoes", "am.echoGens": "_echo_gens", "am.echoUntils": "_echo_untils", "am.restoreEchoes": "_restore_echoes",
}


def _ammo_methods() -> set[str]:
    """`am.<name>` for every `Ammo` method and accessor in ammo.js."""
    text = _AMMO_JS.read_text(encoding="utf-8")
    decl = _AMMO_CLASS_DECL.search(text)
    assert decl, f"no `class Ammo {{` declaration found in {_AMMO_JS}"
    body = text[decl.start():]
    closes = list(_re.finditer(r"^\}$", body, _re.M))
    if closes:
        body = body[:closes[0].end()]
    names = {m.group(1) for m in _METHOD.finditer(body)} - _JS_KEYWORDS - {"constructor"}
    assert len(names) >= 10, f"only {len(names)} ammo.js names parsed: the slice is wrong, not the file"
    return {f"am.{n}" for n in names}


# Refactor #1 (2026-10-04) moved the powerup code out of the Engine class into `PlayerPowerups`. The scan reads
# it too, with a `pu.` prefix so a name the two classes share (`tick`, `reset`, `view`) cannot hide behind the other.
_POWERUP_JS = _pathlib.Path(__file__).resolve().parents[2] / "app" / "src" / "powerup-player.js"
_POWERUP_CLASS_DECL = _re.compile(r"^(?:export\s+)?class\s+PlayerPowerups\s*\{", _re.M)
_POWERUP_FN = _re.compile(r"^export\s+(?:async\s+)?function\s+(\w+)\s*\(", _re.M)


def _powerup_methods() -> set[str]:
    """`pu.<name>` for every `PlayerPowerups` method and every exported function in powerup-player.js."""
    text = _POWERUP_JS.read_text(encoding="utf-8")
    decl = _POWERUP_CLASS_DECL.search(text)
    assert decl, f"no `class PlayerPowerups {{` declaration found in {_POWERUP_JS}"
    body = text[decl.start():]
    closes = list(_re.finditer(r"^\}$", body, _re.M))
    if closes:
        body = body[:closes[0].end()]
    names = {m.group(1) for m in _METHOD.finditer(body)} - _JS_KEYWORDS - {"constructor"}
    names |= {m.group(1) for m in _POWERUP_FN.finditer(text)}
    assert len(names) > 30, f"only {len(names)} powerup-player.js names parsed: the slice is wrong, not the file"
    return {f"pu.{n}" for n in names}


# Architecture round 2, candidate 4: HillListener owns the phone's hill model. Keep its
# mirrored methods visible here even though Engine retains small delegators for call order.
_HILL_JS = _pathlib.Path(__file__).resolve().parents[2] / "app" / "src" / "hill.js"
_HILL_CLASS_DECL = _re.compile(r"^(?:export\s+)?class HillListener\s*\{", _re.M)
_HILL_PAIRS = {
    "hl.cue": "_hill_cue", "hl.audioOn": "_hill_audio_on",
    "hl.sourceAllowed": "_hill_source_allowed", "hl.mine": "_hill_mine",
    "hl.callout": "_hill_callout", "hl.say": "_hill_say",
    "hl.onBeacon": "_on_hill_beacon", "hl.onAdvert": "_on_control_advert",
    "hl.tick": "_hill_tick", "hl.reset": "_reset_hill",
    "hl.letterOf": "_hill_letter_of", "hl.ownershipScored": "_hill_ownership_scored",   # Domination (2026-11-02)
    "hl.noteStations": "_note_stations", "hl.hillsView": "_hills_view",                 # F666: the row of hills
}

# AMMO pickup (2026-10-18): the two powerup-player.js methods the stage mirrors, as a hand-driven grant (the rest of
# `pu.` is pinned below: the stage has no pickup claim, presence or held heavy). Pinned with the phone by
# app/test/fixtures/ammo-grant-cases.json.
_PU_PAIRS = {"pu._ammoShort": "_ammo_short", "pu.grantAmmo": "grant_ammo"}

# 2026-11-08 phone-owned binding repair: make the two new Engine methods' stage twins explicit.
_ENGINE_PAIRS = {"_noteBindSent": "_note_bind_sent", "_bindTick": "_bind_tick", "_bindWrite": "_bind_write", "_gunReadyAt": "_gun_ready_at", "_gunSpawnWaitMs": "_gun_spawn_wait", "_gunButtonsWaitMs": "_gun_buttons_wait", "_gunWaitEnd": "_gun_wait_end"}


def _hill_methods() -> set[str]:
    """`hl.<name>` for every `HillListener` method and accessor in hill.js."""
    text = _HILL_JS.read_text(encoding="utf-8")
    decl = _HILL_CLASS_DECL.search(text)
    assert decl, f"no `class HillListener {{` declaration found in {_HILL_JS}"
    body = text[decl.start():]
    closes = list(_re.finditer(r"^\}$", body, _re.M))
    if closes:
        body = body[:closes[0].end()]
    names = {m.group(1) for m in _METHOD.finditer(body)} - _JS_KEYWORDS - {"constructor"}
    assert len(names) >= 10, f"only {len(names)} hill.js names parsed: the slice is wrong, not the file"
    return {f"hl.{n}" for n in names}


def _engine_methods() -> set[str]:
    """Names declared at one indent level inside the Engine class body -- and ONLY the class body.

    2026-09-12 polish pass: the original pattern only saw `  foo(` / `  async foo(`, so it missed all
    thirteen ACCESSORS — and accessors are where engine.js keeps its config rules (`maxHp`, `maxArmor`,
    `respawnDelayMs`, `respawnType`, `respawnGate`, `stunMs`, `timeLimitMs`). A rule the scan cannot see
    is a rule the stage can silently fail to model, which is the one thing this file exists to catch.
    `static`, `get`/`set` and generator (`*name`) declarations are all read now.

    2026-09-12 polish pass 2: the regex used to run over the WHOLE FILE, so the two module-level
    functions above the class (`handoverPool`, `toks`) were exposed to it too -- today only their `if (`
    lines match (filtered by `_JS_KEYWORDS`), but the first plain call statement either one grew at the
    same two-space indent would have been read as a new Engine method. Slice from the class declaration
    (to its closing brace, if one is found; else to EOF) before scanning.
    """
    text = _ENGINE_JS.read_text(encoding="utf-8")
    decl = _CLASS_DECL.search(text)
    assert decl, f"no `class Engine {{` declaration found in {_ENGINE_JS} -- pinned to the name so a " \
                  f"helper class declared above it can never be the one sliced"
    body = text[decl.start():]
    closes = list(_re.finditer(r"^\}$", body, _re.M))
    if closes:
        body = body[:closes[0].end()]      # the FIRST column-0 `}` closes THIS class; a later one is the next declaration
    methods = {m.group(1) for m in _METHOD.finditer(body)} - _JS_KEYWORDS
    assert methods, f"no methods found inside the Engine class body in {_ENGINE_JS} -- the slice is wrong, not the file"
    return methods | _reconcile_methods() | _ammo_methods() | _powerup_methods() | _hill_methods()


def _stage_methods() -> set[str]:
    """`def`s inside the GunStage class body."""
    text = _STAGE_PY.read_text(encoding="utf-8")
    body = text[text.index("class GunStage"):]
    nxt = _re.search(r"^class ", body[10:], _re.M)
    if nxt:
        body = body[:nxt.start() + 10]
    return {m.group(1) for m in _re.finditer(r"^    (?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", body, _re.M)}


def _snake(name: str) -> str:
    return _re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _unmirrored() -> set[str]:
    stage = _stage_methods()
    return {m for m in _engine_methods() if m not in stage and _snake(m) not in stage
            and _AMMO_PAIRS.get(m) not in stage and _HILL_PAIRS.get(m) not in stage and _PU_PAIRS.get(m) not in stage
            and _ENGINE_PAIRS.get(m) not in stage}


def test_every_new_engine_pair_is_real():
    engine, stage = _engine_methods(), _stage_methods()
    for js, py in sorted(_ENGINE_PAIRS.items()):
        assert js in engine, f"_ENGINE_PAIRS names `{js}`, which engine.js does not declare"
        assert py in stage, f"_ENGINE_PAIRS pairs `{js}` with `{py}`, which GunStage does not declare"


def test_every_ammo_pair_is_real():
    """Each `_AMMO_PAIRS` entry names a method ammo.js declares and a method GunStage declares. A pair whose either half
    was renamed or removed would otherwise call a rule mirrored when it is not."""
    ammo, stage = _ammo_methods(), _stage_methods()
    assert len(_AMMO_PAIRS) >= 10, _AMMO_PAIRS
    for js, py in sorted(_AMMO_PAIRS.items()):
        assert js in ammo, f"_AMMO_PAIRS names `{js}`, which ammo.js `Ammo` does not declare"
        assert py in stage, f"_AMMO_PAIRS pairs `{js}` with `{py}`, which GunStage does not declare"


def test_every_hill_pair_is_real():
    """Each `_HILL_PAIRS` entry names a HillListener method and its GunStage counterpart."""
    hill, stage = _hill_methods(), _stage_methods()
    assert len(_HILL_PAIRS) == 14, _HILL_PAIRS
    for js, py in sorted(_HILL_PAIRS.items()):
        assert js in hill, f"_HILL_PAIRS names `{js}`, which hill.js `HillListener` does not declare"
        assert py in stage, f"_HILL_PAIRS pairs `{js}` with `{py}`, which GunStage does not declare"


def test_every_powerup_pair_is_real():
    """Each `_PU_PAIRS` entry names a PlayerPowerups method the engine scan sees and its GunStage counterpart."""
    engine, stage = _engine_methods(), _stage_methods()
    for js, py in sorted(_PU_PAIRS.items()):
        assert js in engine, f"_PU_PAIRS names `{js}`, which powerup-player.js `PlayerPowerups` does not declare"
        assert py in stage, f"_PU_PAIRS pairs `{js}` with `{py}`, which GunStage does not declare"


# Pinned from the tree of 2026-09-12 (107 names, re-pinned once the accessor scan above started seeing
# getters). Shrinking it is progress; GROWING it needs a reason.
KNOWN_UNMIRRORED = {
    # Polish r1 (2026-11-14): ammo.js reads the engine's BUTTON_BOUNCE_MS through its host; the stage reads BUTTON_BOUNCE_S itself.
    "am.bounceMs",
    # A87 own_change (2026-11-07): an MC uplink fact in Domination only. The stage has no MC and sends no facts; the
    # possession clock it scores from is mirrored. The phone half is tested in app/test/engine.test.mjs.
    "hl.ownChange", "hl.ownTick",
    # Tony 2026-11-14 (the free vent): a pickup equip goes out at once and logs the heat lock it clears. The stage has no pickup
    # equip; the held bind re-equip is mirrored (`_vent_holds`, `_vent_flush`, test_stage_charge_lock).
    "_weapWrite",
    # The EMP perk's THROW (2026-10-24): a LEFT press on the holder's own phone writes a host `$IRTX`. The stage plays a
    # victim gun, which never throws; the victim half (`_empSpec`, `_empWord`, `_stun(empMs)`) is mirrored.
    "_empThrow", "_empHeld", "_empLeftMs", "_empView", "_empPicked",
    # AMMO pickup (2026-10-18): the claim's range test; the stage has no pickup claim or presence (its `_ammo_short` and
    # `grant_ammo` twins are a hand-driven grant, pinned with the phone by app/test/fixtures/ammo-grant-cases.json)
    "pu._inRangeOf",
    # F550: `preflight.headset_ok` reads BrxLink's headset probe; the stage has no BrxLink and no status heartbeat
    "headsetOk",
    # F529: the stage writes the whole head on every arm (`GunStage.arm`), so it has no cleared-head state to restore
    "_headBack",
    # F535: the stage inlines the mode check in `_hill_source_allowed`; it has no KOTH hill left over to drop (`tick`)
    "hl.modeHasHill",
    # F529 (Tony): a failed live head write is a BLE write failure; the stage's writes never fail, so it never heals one
    "_headHeal",
    # F532: the stage has no relink reconcile against a real gun, so no rebooted gun to detect or heal. F640 (2): the same
    # check on an operator RESYNC is not mirrored either, so a stage RESYNC that reads all zeros still predicts a death.
    # A bench sheet must not trust the stage for a rebooted gun.
    "_rebootCheck", "_rebootHeal", "_rebootDeath", "_rebootRetry", "_rebootSend", "_rebootDownProven",
    # DRY #4: private derivations behind statusBody()/state(); the stage keeps its own arithmetic
    "_gunRecoveryPhase", "_tMinusMs", "_respawnLeftMs",
    # asymmetric scanner fallback is a phone-side policy accessor; GunStage models one configured respawn path
    "respawnAutoTeams", "timedRespawn",
    # transport / MC session: the stage talks to a gun, never to Mission Control
    "onMcMessage", "onBleConnected", "onBleDropped", "setWsState", "hydrate", "statusBody", "resume",
    "resumeSchedule", "_event", "_probe", "_checkEcho", "ackEnd", "onResultPush", "resultWait", "markReached", "_leaveEnded",
    # bench 2026-09-17: BrxLink's flap count, passed through to the HUD and MC; no game rule reads it
    "setGunFlapping",
    # F293: BrxLink's `$VERSION` headset probe. The frames it sends and the headset state it shows the HUD; no game rule
    # reads either, and the stage has no BrxLink
    "linkProbeFrames", "setHeadsetJoin",
    # Engine review Lows #12: the O9 snapshot's stun and poison restore after an app restart. The stage is one bench page
    # with no app process to restart and no storage, so it has nothing to save or load.
    "_loadTimed",
    # Cross-lane review #4: the restored times follow the MC clock offset the transport installs after the load. The stage has
    # no persistence and no MC transport, so nothing is restored and no offset ever changes.
    "_restoredClock", "_clockRebase", "pu.clockItems",
    # (ARCH-3, 2026-10-10: `_drainPlayWrites`, `_playSendAt` and `_dropWaitingPlays` left this set and the Engine for
    # app/src/play-queue.js, which this scan does not read. The stage runs app/test/fixtures/play-queue-cases.json: test_stage_play_queue_cases.py.)
    # F272: node/BrxLink liveness and locked-head recovery. The stage is itself the deterministic gun driver,
    # has no phone BLE connection to diagnose, and never models a batch resolving false after a radio-only link.
    "_sendGunProbe", "_gunLockTick", "_beginGunRecovery", "_gunRecoveryWrite", "_gunRecoveryTick",
    # A47 (bench 2026-09-17): dispatches MC's operator `control` (match/player checks, relink hook). The stage has no
    # MC and no BrxLink; its RESYNC GUN and RESPAWN buttons call `_operator_resync` and `revive` directly
    "_operator",
    # pl3 (2026-09-17): `_operatorAct` is `_operator`'s body split out so every outcome reaches MC as an `operator_result`
    # fact. The stage has no MC and no facts; its refusals are mirrored inline in `_operator_resync`.
    "_operatorAct", "_operatorResult", "_operatorResyncProbeStarted", "_operatorResyncProbeSent",
    "_operatorResyncSendProbe",  # waits for the phone's BLE query owner before sending the operator probe
    # pl3 (2026-09-17): retries a BrxLink batch that resolved false. The stage's `write` has its own retry (it
    # reconnects and sends again on an exception), and its fake and real managers never resolve a batch false.
    "_writeMust",
    # (`_writeLife` left this set with F493: the stage's `_write_life` mirrors its queued-burst hold. Its pl4 half, what
    # a batch that resolved false leaves behind, stays unmirrored: the stage's batches never resolve false.)
    # F416 (2026-09-26): the check that follows such a batch (ask the gun, re-send to an unspawned one) and the radio-quiet
    # window that keeps the phone's station scan off the spawn write. The stage's batches never resolve false, and it
    # runs no station scan of its own.
    # The weapon query and bounded repair also run only after a phone BLE batch resolves false.
    "_spawnAsk", "_spawnQuery", "_spawnCheckSeen", "_spawnRetry", "_spawnIntercept", "_spawnLanded", "_spawnCheckLive", "_spawnCheckDownMs", "radioQuiet", "_quietWrite",
    "_spawnCheckOver",   # F416 r3: the same check's after-the-whistle guard
    "_protectAgain",   # brx-desk-emu review: the lost-write protection repair; the stage batches never fail
    # Bench 2026-11-14: a write our own JS code threw on (`_writeFault`) and the revive hold after it (`_writeBugged`). The
    # stage runs no JS write path and its batches never fail, so there is no code fault for it to model.
    "_writeFault", "_writeBugged",
    # F542: keeps a `$SPAWN`'s own `$LCD` echo from answering a slot query (`_askSlot`, no caller since d7194e82) asked
    # before the burst reached the gun. The stage needs no filter: `_ask_slot` refuses while a life burst is queued.
    "_spawnLcdEcho",
    "_stunArmAtSend",   # cross-lane r2 C1: arms a stunned burst the PLAY queue held past the expiry; the stage has no play queue
    # pl4 (2026-09-17): the HUD's OVERHEAT word (`overheatShown`): display only. The stage has no OVERHEAT word;
    # the game rule, the lockout line that exempts no_fire, is mirrored in `_heat_blocks_fire` (HEAT_LOCKOUT = 99).
    # Maint review 2026-09-17 renamed the pair so the names say which is which: `heatBlocksFire` is the
    # mechanic (mirrored), `overheatOnHud` is the display (pinned here). Both live in app/src/ammo.js now.
    "am.heatLockFrame", "am.heatLockPress", "am.overheatOnHud",
    # Engine split (b): the heat readings' small doors. The stage records heat inline in `_on_ammo` and clears it inline in
    # `_after_spawn`; `heatOf` and `heatedEver` are the HUD's heat bar (`state().heat`, `heatEverSeen`), display only.
    "am.noteHeat", "am.forgetHeat", "am.heatOf", "am.heatedEver",
    # Engine split (b): the reload takeover's view and doors. `reloading` is the Engine's accessor over `am.reloading` (the
    # stage keeps a plain `reloading` attribute, which this def scan cannot see); `am.reloadingMs` is the HUD's clock (the
    # stage's is `_reloading_view`, pinned with the Engine's `reloadingMs` delegate below); `am.reloadOpen` is the stand-down
    # table's question, inline on the stage; the stage clears its takeover inline (`dropReload`).
    "reloading", "am.reloadingMs", "am.reloadOpen", "am.dropReload",
    # Engine split (b): the ALT swap's view and doors. `switching` is the Engine's accessor over `am.switching` (a plain
    # attribute on the stage); `am.switchingMs` is the HUD's SWITCHING clock (display; the Engine's `switchingMs`
    # delegate is pinned below); `am.swapOpen` is the stand-down table's question and `am.cancelSwap` the death/revive
    # clear, both inline on the stage; `am.setSwitching` and `am.equipped` are the powerup module's doors, and the stage
    # models no powerup (see the A56 note below). `am.setMag` is the same: the reconcile re-arm of a held heavy.
    "switching", "am.switchingMs", "am.swapOpen", "am.cancelSwap", "am.setSwitching", "am.equipped", "am.setMag",
    # Engine split (b): the engine's side of one ammo report (ammo.js `onAmmo` calls each one). The stage does
    # `_roundsLeft`'s work (the first-shot arm, the shot count) inline in `_on_ammo`; `_tryoutAmmo` is the try-out
    # panel's confirmation (`_tutorial`, pinned below); `_resyncAmmo` is the §3.10 resync, pinned with `_resyncEvidence`.
    # `am.endDrySpell` is the RELOAD nag's reset, inline on the stage.
    "_roundsLeft", "_tryoutAmmo", "_resyncAmmo", "am.endDrySpell",
    # Engine split (b): named reads in place of raw field reads. `am.lastMag` is the try-out baseline (`_tutorial`, pinned
    # below); `am.altSwap` is the F416 check's question (no F416 on the stage); `am.swapFrom` and `am.swapTo` are the HUD's
    # SWITCHING from and to (`state()`), display only.
    "am.lastMag", "am.altSwap", "am.swapFrom", "am.swapTo",
    # app lifecycle + the A26 pick debounce: the stage has no foreground/background and no MC to pick from
    "_awake", "commitPick",
    # F202: local picker/storage operation; GunStage has no phone-owned gun binding to clear.
    "forgetGun",
    # field 2026-09-17: the kill banner's victim name, resolved from MC's `feedback`; the stage has no MC and no banner
    "victimName",
    # S57 (2026-09-23, docs/ir-callouts.md): the IR callout bus's receiver -- presentation only, no game rule.
    # It never books a death/kill/score (MC's own facts already did that), only a HUD chip and a locally-picked
    # cue; the stage has no HUD and no cue picker to mirror either half against.
    "_onIrCallout", "_irKillConfirmed", "_takeKillMatch",
    # 2026-09-24 (docs/announcer.md): an MC alert or the node's clock warning as one announcer-queue item. The stage has
    # no MC and no HUD; its hill callouts keep their own queue behaviour (the later hill word preempts, the tick waits out
    # the clip), which `_hill_busy_until` mirrors. F478: the pool lines (`_announceStatus`) are mirrored (`StatusAnnouncer`).
    "_announceAlert",
    # 2026-09-24 (docs/announcer.md, "The three lanes"): the HUD's alert lanes, written as each event arrives. Presentation
    # only: they write no gun frame, say no line and move no score, and the stage has no HUD to draw them on.
    "_lanesOf", "_heroUntil", "_laneKill", "_laneUpdate", "_laneName", "_laneObj", "_laneFeed",
    # ARCH-2 (architecture review 2026-10-10): the takeover that holds the HUD's centre (`state().presented.takeover`) and
    # REDEPLOYED's end in it. Presentation only: the stage has no HUD overlay, and the weapon delay and the burst send they
    # read are mirrored in their own right (`_trigger_live`, `_life_burst_waiting`, `weapon_arming_s`). `_activeCardNow`:
    # the ACTIVE bubble's own record after a swap, read by the switch card's clock (`_switchCardUp`, pinned below).
    "_takeover", "_redeployUntil", "_takeoverLatch", "_activeCardNow",
    # 2026-09-26 (F400 final): the switch card pauses the lanes' clocks. Presentation only, as above.
    "_cardTick", "_switchCardUp", "_lanePaused", "_laneAge", "_lanesShown",
    # 2026-10-02 (Tony: "any hud alerts a down player doesnt get tho"), #5 presentation gate (2026-10-04): the ONE gate every
    # visual channel goes through (the lanes, the announcer's card, the S57 callout, the hill card, the powerup hint, ITEM
    # LOST), its predicates, and `state().presented`, what the HUD draws. Presentation only: it drops a HUD item while down,
    # never a voice line, a gun frame or a score, and the stage has no HUD to draw it on.
    "_alertsMissed", "show", "_presentable", "_presented",
    # 2026-10-02 (Tony): HILL CAPTURE STARTED, the hill badge when any team's capture begins, and the drainer it infers.
    # It writes only that lane badge and a log line: no gun frame, no voice line, no score. Presentation only, as above.
    # 2026-09-24 (docs/announcer.md, "The gun's audio FIFO"): the must-hear `$PLAYX` flush. F478 ported the FIFO model
    # itself (`GunAudio`, `_audio_write`, `_audio_hit`); the stage writes no must-hear line (no MC kill confirm, no lead
    # change), so it has nothing to flush for.
    "_sayMust",
    # X3 (2026-09-24): the fill-last write order IS mirrored, inline in `spawn`/`revive`; the helper's other half is the
    # F416 re-send of a lost burst, and the stage's batches never resolve false (see `_writeLife` above)
    "_writeSpawnBurst",
    # bench 2026-09-17: the phone's day/night HUD skin and its per-MC-session pick; HUD chrome, no LED or game rule
    "setNight", "ownNightChoice", "_autoNight", "_loadNight", "_storeNight",
    # bench 2026-09-17: the ammo gauge's shot-ready cue ($WEAP token 14 timed from $ALCD); HUD display only, no game rule
    "_fireIntervalMs", "shotCooldown",
    "feedback", "alert", "control", "_cue",
    # Engine split (a), 2026-10-04: every `rc.` name is app/src/reconcile.js (`Reconcile`), the relink reconcile (it was
    # `_beginReconcile`/`_endReconcile` here): its window, begin, end and clock, the F416 spawn-check hold, and the
    # questions the engine asks it. ONE reason for the group: GunStage has no reconcile at all (its BLE drop only
    # marks the link down until the next write reconnects; stage.py "no reconcile-on-drop re-arm"), so it has no window
    # to ask. `reconciling` is the Engine's own view of the same window (a test stages one through its setter).
    "reconciling", "rc.window", "rc.clear", "rc.active", "rc.ownsRearm", "rc.infersNothing", "rc.disarmed", "rc.outOfBand",
    "rc.begin", "rc.end", "rc.tick", "rc.holdSpawnCheck",
    # Engine split (b), 2026-10-04: the ammo module's small doors. The stage resets its own maps inline where a life or a
    # head starts (`_after_spawn`, and `arm` for the head), and writes `_prev_ammo`/`_prev_reserve` inline after its own re-arms,
    # so `forgetShown` and `setPrev` have no method to pair with (bug 3a gave `forgetCounts` one: `_forget_counts`). `pressedRounds` is the F416 spawn
    # check's question (`_spawnCheckSeen`, pinned above): the stage has no F416 check.
    "am.forgetShown", "am.setPrev", "am.pressedRounds",
    "_beginResync", "_resyncButton", "_resyncDone", "_resyncEvidence", "_resyncNotLive", "_resyncTick",
    # persistence + config application (the stage is configured directly, not by a pushed bundle)
    "_save", "_load", "_set", "_changed", "clearPersisted", "_applyConfig", "_assign", "_write",
    "am.saved", "am.restore",   # F164: the live counts a reconcile re-arms survive an app restart; the stage never restarts
    "am.heatSaved", "am.heatRestore",   # T2 r1: the heat lockout survives an app restart; the stage never restarts
    # T2 r1: the phone's possession tally belongs to one match id; the stage has no MC welcome and reports no possession
    "hl.begins", "hl.rival", "hl.report", "hl.holdTally", "hl.accrue", "hl.accrueStations", "hl.hill",
    # Engine keeps these doors for call order and persistence; the listener owns their state and rules.
    "_accrueHold", "_reportPossession", "hill", "_possessionSaved",
    # F444: the ENEMY CAPTURED card is a HUD lane item only (no write, no sound), like `hl.begins`' badge; the stage has no lanes
    "hl.enemyCaptured",

    "_writeHead", "_writeTeardown", "feedFrame", "reset",
    # B1 (2026-09-12): catches an MC `assign` that re-teams the roster without a config re-push rewriting
    # the gun's $TID. It reads the head `_writeHead` wrote and fires only off `_assign` — both of which
    # are transport/MC-only and already pinned here. The stage is configured directly (no `assign`, no
    # pushed head), so there is no divergence for it to detect.
    "_checkTeamVsHead",
    # kitting / loadout browser — HUD surface, no stage equivalent
    "browse", "canPick", "conflictFor", "kitOpen", "loadoutView", "perkRow", "weaponRow", "slotRule",
    "requestLoadout", "_loadoutAck", "dismissTryout", "_tutorial", "setReady", "_loadAmmo",
    "_cancelPick", "_flushPick", "_sendPick",     # A26: the 400 ms tap-to-equip debounce, browser-only
    # A91: the KIT screen voice picker, HUD only (the stage has no kit; MC's preview reaches it as no `apply`)
    "voiceList", "shownVoice", "canPickVoice", "requestVoice", "stepVoice", "_flushVoice",
    # briefing / history / roster display
    "openBriefing", "closeBriefing", "historyEntry", "nameOf", "weaponNameOf",
    # lifecycle the stage drives by hand from its own clock
    "startAt", "tick", "_spawn", "_revive", "_endLocal", "_triggerPulled", "_onHp",
    # Engine split (c), 2026-10-04: `_onHp`'s steps. GunStage still models them in one body, `_on_pools` (its pools,
    # poison echo, shield, low-health alert, hit and moments) plus `_hurt_debounced` (the low-health line), so these
    # names have no same-named stage method. The BEHAVIOUR is compared by the hp-* golden traces
    # (test_golden_traces.py), each gap named in its own `stage_ignores`. `_hpHeadsetReassert` now has its own
    # `_hp_headset_reassert` on the stage, so it is not listed.
    "_hpTakePools", "_hpPoolEffects", "_hpDotEcho", "_hpShield", "_hpLowHealth", "_hurtLineArm", "_hurtLineTry",
    "_hpDamageWord", "_hpHitTaken", "_hpShotGroup", "_hpResolveWeapon", "_hpMoment",
    "_hpGainMoment", "_hpSettle", "_hpDeathCheck",
    "respawnHint", "heldMs", "switchWindowMs",
    # LED readout internals: the stage models the READOUT, not each paint step
    "_gunReadoutPaint", "_gunReadoutPaintLevels", "_gunReadoutTick", "_readoutAnimStart",
    "_readoutConfiguredPools", "_readoutFullLevel", "_readoutLevel", "_readoutSettle",
    "_headsetDeath", "_headsetRest", "_reassertDeathBlink",
    # roles + stations
    "_carrier", "_setRole", "_respawnStation", "_stationRevivable", "setStations",
    # A56 (S58, docs/spec/powerups.md), ON by default since F372 (`--no-powerups` turns it off): NO pins here any more.
    # Refactor #1 (2026-10-04) moved every powerup method (the claim, the grant, the held heavy, the overshield, the
    # spawn announcer and the HUD's view) out of the Engine class into `PlayerPowerups` (app/src/powerup-player.js),
    # which this scan does not read. They are no more mirrored than before: the stage still models neither a powerup
    # station's advert (its median RSSI and `taker` byte) nor the match clock's spawn schedule, and the gun-facing writes
    # are still the part to port, as a hand-driven stage button, once Sitting A has proved the spare slot. The engine's
    # side is now only calls into `this.pu` from methods already pinned or mirrored here (`tick`, `_revive`, `_death`,
    # `rc.end`, `_stunRestore`, `am.onAmmo`, `setStations`, `state`). F425: `_puNextInMs` is gone too.
    # Every `pu.` name below is app/src/powerup-player.js (`PlayerPowerups` + its exported functions). ONE reason for the
    # whole group: the bench stage has no powerup stations. It models neither a station's advert (median RSSI, `taker`
    # byte) nor the match clock's spawn schedule. Port them, as a hand-driven stage button, once Sitting A has proved the
    # spare slot. The engine's own side is only calls into `this.pu` from methods already pinned or mirrored here.
    "pu._advertOf", "pu._atCap", "pu._backResend", "pu._backTick", "pu._claimTick", "pu._counts", "pu._elapsed",
    "pu._equip", "pu._headWeap", "pu._itemCharges", "pu._loadoutSlot", "pu._median", "pu._onHeavy",
    "pu._osProtectFrames", "pu._osRestore", "pu._osTick", "pu._station", "pu._switchCard", "pu._takerCheck",
    "pu._threshold", "pu._walkedAway", "pu._weapFor", "pu.afterRearm", "pu.back", "pu.backPending", "pu.claimView",
    "pu.claimable", "pu.disarmRows", "pu.end", "pu.grant", "pu.grantShield", "pu.grantWeapon",
    "pu.heavyMatches", "pu.heavyOnTrigger", "pu.held", "pu.isHeldSlot", "pu.items", "pu.keepHeld",
    "pu.lostEquip", "pu.onAltPressed", "pu.onAmmo", "pu.onAssumedSwap", "pu.onConfirmedSwap", "pu.onDeath",
    "pu.onHp", "pu.onRevive", "pu.onReviveStart", "pu.onSelect", "pu.onShieldFrame", "pu.onStations",
    "pu.overshield", "pu.overshieldPset", "pu.protectUntil", "pu.psetNow", "pu.psetWithShieldMax",
    "pu.reconcileRearm", "pu.stunRearm", "pu.reequipInRearm", "pu.repairLostEquip", "pu.repairUnpulled", "pu.reset",
    "pu.restore", "pu.restoreRows", "pu.setPset", "pu.snapshot", "pu.spawnCard", "pu.swapCard", "pu.tick",
    "pu.tickAnnounce", "pu.view", "pu.puSpawnIndex", "pu.puSpawnAt", "pu.burstWithHeld",
    # S42/F259 node-driven recoil (the `$TMP` t4 accuracy writer, `_recoilProfile` .. `_recoilObserve`,
    # `_holdAccuracyWrites`, `_nativeAccuracyHold`, `_headAccuracy`, `_activeWeaponId`, `recoilEnabled`) is
    # MIRRORED now (2026-10-10): the stage reads the same `weaponRow(id).recoil` off its compiler's catalogue
    # and writes the same frames, pinned by the three ammo-recoil golden traces and test_stage_recoil.py. The smoke
    # tell (`_smoke*`) is mirrored too, so a smoke and the EMP both own t4 natively; the powerup-equip hold is not.
    # ---- accessors (2026-09-12: newly VISIBLE to the scan, not newly unmirrored) ----
    # config values the stage resolves into plain attributes rather than same-named accessors:
    # `stun_s` is the stage's `stunMs` under the unit it works in (seconds). `self.max_hp`/
    # `self.max_armor` (F213, 2026-09-16) are set in `recompile()` from `mc.frames.head_pool()` on the
    # freshly compiled bundle -- the same pool-off-the-`$PSET` reading engine.js's `_headPool` does --
    # so both sides carry per-player overrides and the body_armor perk the same way. Mirrored in
    # substance, not in name; `_headPool` itself is inline in `recompile()`, not a separate method.
    # S45: `maxShield` joins them -- `self.max_shield`, set in the same place from `mc.frames.head_shield()`
    # (`$PSET` t5, the shield CEILING). Same reading, same source, a plain attribute rather than a getter.
    "maxHp", "maxArmor", "maxShield", "stunMs", "_headPool",
    # match CLOCK: the stage has none. The operator drives spawn, revive and end by hand from the
    # bench script, which is why `startAt`/`tick`/`_endLocal` are pinned above; these are the config
    # readers that only a self-running clock would need.
    "respawnDelayMs", "respawnType", "respawnGate", "timeLimitMs", "goLiveT", "endT",
    # display helpers over `this.team` / the equipped weapon — HUD surface, no gun-side behaviour
    "teamTid", "teamKey", "weaponName",
    # `stunEnabled` is deliberately ABSENT: the stage has `stun_enabled`, and it must stay paired.
    # S53: `_aimView` is the HUD accuracy pill's read model; the stage has no pill. The smoke tell itself
    # (`_smokeObserve`/`_smokeCheck`/`_smokeClear`) IS ported, because it holds the recoil `$TMP` writer
    # (`_nativeAccuracyHold`) and re-dirties it when the smoke ends (Codex r1 on the recoil port).
    "_aimView",
    # S56 "what hit me": names the weapon behind a hit off the roster/catalog HIR magnitude table and keeps a
    # per-life damage taken/dealt ledger for the HUD (reads `weaponRow`/`nameOf`, both already pinned above,
    # plus MC's own `feedback{kind:'hit'}` relay). Writes nothing to the gun and changes no game rule -- not
    # `alive`, not `hp`, not scoring -- only what the HUD shows about who or what hit this player and who this
    # player hit, so there is nothing here for the stage, which predicts the GUN, to port.
    "_resolveHitWeapon", "_lethalWeapon", "_lifeBookHit", "_lifeBookDot", "_freshLedger", "_resetLifeLedger",
    "_ledgerSnapshot", "_bookDealtHit", "_lifeForFact",
}


def test_f206_every_stage_write_puts_the_team_back_after_a_pset_like_the_phone():
    """F206 (bench 2026-09-16): any `$PSET` clears the gun's team until a `$TID` follows; `$SPAWN` and `$SIR` do not.
    engine.js `_write` -> `_tidAfterPset` restores it in ONE place; the stage's `write` must do the same, or a
    bench run from the stage tests a different gun."""
    from _stage import mk_stage
    from _stage import tid_follows_pset
    js = _ENGINE_JS.read_text(encoding="utf-8")
    # ORDER, not presence. A string-presence assertion cannot see an ordering, and the ordering is the
    # behaviour: insert the `$TID` first and a denied `$PSET` dropped afterwards leaves the `$TID` behind as
    # an orphan, because `$TID` is a KNOWN command the deny filter has no reason to take. The gun would read
    # a team byte for a `$PSET` that never arrived. Both `_write` bodies must therefore DENY FIRST, then
    # restore the team, and this guard reads both bodies rather than trusting either comment.
    for label, body, deny, tid, queue, bind in (
            ("engine.js `_write`", _fn_body(js, "  _write(frames, why, options = undefined, playScheduled = false, onSent = null, mustHear = false) {", "\n  }"),
             "deniedCommand(f)", "frames = this._tidAfterPset(frames);", "return this._gun.enqueue(frames, why", "frames = this._bindRows(frames);"),
            ("stage.py `write`", _fn_body(_STAGE_PY.read_text(encoding="utf-8"),
                                          "    async def write(self, frames: list[str], why: str", "\n    async def _send_job"),
             "protocol.is_denied(f)", "self._tid_after_pset(frames)", "return await self._send_job", "self._bind_rows(frames)")):
        assert deny in body and tid in body, \
            (f"{label}: the deny filter and the $TID restore are not both in this function's CODE (stage.py: `write` alone, which ends where `_send_job` starts). A "
             "comment mentioning either one does not count -- `_fn_body` strips comments on purpose.")
        assert bind in body and body.index(tid) < body.index(queue) < body.index(bind), \
            f"{label}: resolve button bindings after the play queue sends the write"
        assert body.index(deny) < body.index(tid), \
            (f"{label} restores the team BEFORE it drops denied frames. A denied $PSET would then leave an "
             "orphan $TID on the gun. Deny first, then $TID -- and keep the two sources in the same order, "
             "or a bench run from the stage predicts a phone that does something else.")

    async def run():
        st, mgr = mk_stage(tid=1)   # F413: TDM's own default no longer rosters tid 2 at all
        await st.connect("FA:KE:00:00:00:01")
        await st.arm()
        head = tx(mgr)
        assert head.index("$TID,1,*") > max(i for i, f in enumerate(head) if f.startswith("$PSET,")), \
            "the head already ends on $TID after its $PSET: nothing added"
        assert head.count("$TID,1,*") == 1
        st.bundle["cues"]["countdown"] = ""
        for step in (st.spawn, st.revive):
            n = len(tx(mgr))
            await step(); await settle(st)
            new = tx(mgr)[n:]
            psets = [i for i, f in enumerate(new) if f.startswith("$PSET,")]
            assert psets, f"{step.__name__}: the bundle carries a scream pool, so a $PSET rides this write"
            # An ORDERING, not an index (`test_stage.tid_follows_pset`). F206 was fixed on two branches at
            # once and the merge keeps both cures: the compiled burst re-asserts `$TID` after `$SPAWN`, and
            # `_tid_after_pset` covers a write that carries none. The F209 twin now puts eleven disarmed
            # `$SIR` rows between the `$PSET` and that `$TID`, so the old next-index assertion was pinning a
            # frame order rather than the rule. The count pins the other half: the two cures must not both
            # fire, or the gun reads a redundant team byte in the burst it can least afford one.
            assert tid_follows_pset(new, 1), new
            assert new.count("$TID,1,*") == 1, new
        # a write with a $PSET and NO $SPAWN gets the team too
        n = len(tx(mgr))
        await st.write([st.bundle["pset_pool"][0], "$AMMO,0,1,1,1,*"], "lone pset"); await settle(st)
        assert tx(mgr)[n:] == [st.bundle["pset_pool"][0], "$TID,1,*", "$AMMO,0,1,1,1,*"]
        # a $TID already after the $PSET wins and is not doubled; a write with no $PSET is untouched
        n = len(tx(mgr))
        await st.write([st.bundle["pset_pool"][0], "$TID,3,*"], "flip"); await st.write(["$SPAWN,,*"], "spawn only")
        await st.write([st.bundle["pset_pool"][0]], "after flip"); await settle(st)
        assert tx(mgr)[n:] == [st.bundle["pset_pool"][0], "$TID,3,*", "$SPAWN,,*", st.bundle["pset_pool"][0], "$TID,3,*"]
    asyncio.run(run())


def test_stage_ports_every_engine_method_it_claims():
    """Fails when a NEW `app/src/engine.js` method has no same-named `GunStage` counterpart.

    The stage's only purpose is to PREDICT the phone. A rule that exists on one side and not the other
    is a bench run that proves nothing — verified against a fiction. If the new name is genuinely
    node-only (transport, storage, HUD chrome), add it to `KNOWN_UNMIRRORED` with a comment; if it is a
    game rule, port it to `brx_mcp/stage/stage.py`.
    """
    unmirrored = _unmirrored()
    new = sorted(unmirrored - KNOWN_UNMIRRORED)
    assert not new, (
        "new engine.js, powerup-player.js (`pu.`), reconcile.js (`rc.`), ammo.js (`am.`) or hill.js (`hl.`) method(s) with no GunStage counterpart — port them to the stage, or pin them in "
        "KNOWN_UNMIRRORED with a reason: " + ", ".join(new))
    # A pinned name that no longer turns up unmirrored is EITHER ported to the stage OR gone from
    # engine.js (removed, renamed, or moved out of the class body). Those need opposite follow-ups, and
    # the old message asserted the happy one for both — sending a reader to look for a stage method that
    # was never written. Say which it is; fail either way, so the pin gets cleaned.
    engine = _engine_methods()
    stale = sorted(KNOWN_UNMIRRORED - unmirrored)
    ported = [m for m in stale if m in engine]
    vanished = [m for m in stale if m not in engine]
    assert not stale, "; ".join(filter(None, [
        ("now mirrored on the stage — delete them from KNOWN_UNMIRRORED so the set keeps shrinking: "
         + ", ".join(ported)) if ported else "",
        ("no longer declared in app/src/engine.js, powerup-player.js, reconcile.js, ammo.js or hill.js at all (REMOVED or RENAMED, not mirrored) — find the new "
         "name and re-pin it, or drop the entry: " + ", ".join(vanished)) if vanished else "",
    ]))


def test_the_mirror_scan_sees_both_classes():
    """The floor: two empty sets agree perfectly. Both parsers must find real methods."""
    eng, stg = _engine_methods(), _stage_methods()
    assert len(eng) > 100, f"only {len(eng)} engine.js methods parsed — the declaration pattern moved"
    for getter in ("maxHp", "respawnDelayMs", "timeLimitMs", "stunEnabled"):
        assert getter in eng, (f"`get {getter}()` is not parsed out of engine.js — the accessor pattern "
                               "regressed and every config RULE is invisible to this file again")
    assert len(stg) > 100, f"only {len(stg)} GunStage methods parsed — the class body pattern moved"
    mirrored = eng - _unmirrored()
    assert len(mirrored) > 25, f"only {len(mirrored)} engine methods resolve to a stage method"
    for known in ("_hillTick", "am.reloadTick", "_stun"):
        assert known in mirrored, f"{known} should pair engine.js with GunStage but does not"


def test_pl4_an_energy_weapon_watchdog_covers_a_held_recharge_that_lands_3_9_s_after_the_pull():
    """ammo.js `reloadDeadline` (pl4, Energy Rifle bench 2026-09-17): a hold refills the whole cell 3.5-3.9 s
    after the pull. An energy weapon waits at least ENERGY_REFILL_MAX_S + RELOAD_GRACE_S from the pull."""
    js = (pathlib.Path(__file__).resolve().parents[2] / "app" / "src" / "ammo.js").read_text(encoding="utf-8")   # engine split (b)
    assert f"ENERGY_REFILL_MAX_MS = {int(GunStage.ENERGY_REFILL_MAX_S * 1000)};" in js

    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        st.player["loadout"]["weapons"][0] = {"weapon_id": "energy_rifle"}
        st.alcd(mag=10, reserve=600); await settle(st)
        st.reload(); await settle(st)
        assert st._reload_deadline() >= st.reloading["at"] + 3.9 + 0.6, st.reloading
        st._end_reload("fired")
        st.player["loadout"]["weapons"][0] = {"weapon_id": "assault_rifle"}
        st.reload(); await settle(st)
        assert st._reload_deadline() == st.reloading["at"] + st.reloading["s"] + max(0.6, st.reloading["s"] * 0.5), "control: a bullet weapon keeps its ceiling"
    asyncio.run(go())


def test_f669_the_gun_s_own_energy_reload_books_the_refill_lag():
    """ammo.js `reloadPulled` (F669; bench F500 3.03 s): the gun's own Energy Rifle refill lands ENERGY_REFILL_LAG_S after
    its reload_s, so the reload's nominal length books it. A bullet weapon keeps reload_s."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)
        st.player["loadout"]["weapons"][0] = {"weapon_id": "energy_rifle"}
        st.alcd(mag=10, reserve=600); await settle(st)
        st.reload(); await settle(st)
        assert not st.reloading["soft"], st.reloading
        assert abs(st.reloading["s"] - (st._reload_s() + S.ENERGY_REFILL_LAG_S)) < 1e-9, st.reloading
        st._end_reload("fired")
        st.player["loadout"]["weapons"][0] = {"weapon_id": "assault_rifle"}
        st.reload(); await settle(st)
        assert abs(st.reloading["s"] - st._reload_s()) < 1e-9, "control: a bullet weapon keeps reload_s"
    asyncio.run(go())


# ======================================================================================================
# Maint review 2026-09-17 -- what the method scan above CANNOT see
# ======================================================================================================

#: Fields published by engine.js `state()` INLINE (not through a method) that the stage deliberately does
#: not mirror. `_engine_methods()` reads method declarations, so an inline `state()` field is invisible to
#: it: a game rule that ships as one of these would slip past the whole file. Each entry needs a reason.
KNOWN_UNMIRRORED_STATE = {
    # MC's mid-match leaderboard, pushed to the node as `feedback`/`score` and read back out for the HUD's
    # results overlay. It is MC's own arithmetic arriving over the wire, not a rule the node computes, and
    # the stage has no MC session to receive it (`onMcMessage` is already pinned in KNOWN_UNMIRRORED). A
    # stage-side copy would be a hand-typed fiction of MC's board, which is worse than not having one.
    "scoreRows",
}


def _state_fields() -> set[str]:
    """The top-level keys engine.js `state()` returns, read from the source text.

    Slices from `  state() {` to the first line that is exactly the method's closing brace, then takes every
    `name:` at the object-literal indent. `^      (\\w+):` is that indent: a deeper one is a nested object
    (`preflight`, `station`), and a shallower one is not inside the literal at all.
    """
    text = _ENGINE_JS.read_text(encoding="utf-8")
    i = text.index("\n  state() {")
    body = text[i:]
    body = body[:body.index("\n  }\n")]
    return {m.group(1) for m in _re.finditer(r"^      (\w+):", body, _re.M)}


def test_a_state_field_the_method_scan_cannot_see_is_still_pinned():
    """Every name in KNOWN_UNMIRRORED_STATE must still be an engine.js `state()` field AND still absent from
    the stage. Both halves fail loudly: a renamed or deleted field leaves a lying pin, and a field somebody
    HAS mirrored should be dropped from the set so it keeps shrinking."""
    fields, stage = _state_fields(), _stage_methods()
    stage_text = _STAGE_PY.read_text(encoding="utf-8")
    for name in sorted(KNOWN_UNMIRRORED_STATE):
        assert name in fields, (
            f"`{name}` is pinned as an unmirrored engine.js `state()` field but `state()` no longer publishes "
            f"it -- find the new name and re-pin it, or drop the entry")
        snake = _snake(name)
        assert snake not in stage and f'"{snake}"' not in stage_text, (
            f"`{name}` is mirrored on the stage now (`{snake}`) -- delete it from KNOWN_UNMIRRORED_STATE")
    assert "scoreRows" in fields, "the results overlay's only input vanished from `state()`"


# ---- the stand-down table (engine.js `STAND_DOWN` / GunStage `_STAND_DOWN`) ---------------------------

_STAND_DOWN_CALL = _re.compile(r"_standDown\(\[([^\]]*)\]", _re.S)
_STAND_DOWN_CALL_PY = _re.compile(r"_stand_down\(\(([^)]*)\)", _re.S)


def _table_names(text: str, marker: str, end: str) -> list[str]:
    """The ordered names declared in a stand-down table, read from the source text. `marker` is the table's
    declaration line and `end` the line that closes it; only the first quoted word of each row is a name."""
    body = text[text.index(marker) + len(marker):]
    body = body[:body.index(end)]
    return [m.group(1) for m in _re.finditer(r"""^\s*[\[(]['"](\w+)['"]""", body, _re.M)]


def test_every_stand_down_name_used_is_a_name_the_table_declares():
    """The table only removes the copies if a call site cannot invent a name. `_standDown` ignores an unknown
    name on purpose -- throwing at a player mid-match would be worse than the missing guard -- so the typo has
    to be caught HERE instead, on both sides.

    CONTROL: the tables are non-empty and the scan finds real call sites, so an empty set cannot pass."""
    js = _ENGINE_JS.read_text(encoding="utf-8")
    py = _STAGE_PY.read_text(encoding="utf-8")
    js_names = _table_names(js, "const STAND_DOWN = [", "\n];")
    py_names = _table_names(py, "_STAND_DOWN: tuple[tuple[str, Callable[[GunStage], bool]], ...] = (", "\n    )")
    assert len(js_names) >= 10 and len(py_names) >= 5, (js_names, py_names)
    assert set(py_names) <= set(js_names), (
        "the stage declares a stand-down name engine.js does not: " + ", ".join(sorted(set(py_names) - set(js_names))))
    # the stage's subset keeps the engine's ORDER, so `_operator_resync`'s refusals come out in the phone's order
    assert py_names == [n for n in js_names if n in set(py_names)], (py_names, js_names)

    js_calls = _STAND_DOWN_CALL.findall(js)
    py_calls = _STAND_DOWN_CALL_PY.findall(py)
    assert len(js_calls) >= 7, f"only {len(js_calls)} `_standDown([...])` call sites found in engine.js"
    assert len(py_calls) >= 3, f"only {len(py_calls)} `_stand_down((...))` call sites found in stage.py"
    for call in js_calls:
        for name in _re.findall(r"""['"](\w+)['"]""", call):
            assert name in js_names, f"engine.js `_standDown([{call.strip()}])` names `{name}`, which the STAND_DOWN table does not declare"
    for call in py_calls:
        for name in _re.findall(r"""['"](\w+)['"]""", call):
            assert name in py_names, f"stage.py `_stand_down(({call.strip()}))` names `{name}`, which `_STAND_DOWN` does not declare"


# ======================================================================================================
# The RELOAD nag and SHIELDS ONLINE -- the two cues the NODE owes the player, mirrored from engine.js `_dryPull` / `_onHp`
# ======================================================================================================

def _nag_live(st, clock):
    """Live, past spawn protection, with an EMPTY magazine and reserve still behind it."""
    st._inject_rx("$LCD,45,70,0,0,30,90,*")
    st._inject_rx("$ALCD,30,100,0,192,0,*")
    st._inject_rx("$ALCD,0,100,0,192,0,*")


def _pull(st, clock):
    st._inject_rx("$BUT,0,1,*"); clock.advance(0.2); st.poll()
    st._inject_rx("$BUT,0,0,*"); clock.advance(0.2); st.poll()


def test_the_fifth_dry_pull_says_reload_and_then_every_third():
    """The RELOAD nag (Tony, bench 2026-09-18): pulls 1-4 of a dry spell are the player finding out; the 5th and every
    3rd after it say RELOAD. CONTROL: the loaded gun above fires none of them, and a reload starts the
    count over -- so a count that simply never resets, or one that nags on every pull, fails here."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        # Recoil off: `_nag_live` empties the magazine by injected frames the fake gun never fired, so a recoil `$TMP`
        # write would bring back the fake's own (full) `$ALCD` echo and read as a reload. The nag is the subject here.
        st.config["recoil"] = False; st._recoil_arm("test: recoil off")
        assert st._recoil is None
        nag = st.bundle["cues"]["reload_nag"]
        _nag_live(st, clock)
        n = mark(mgr)
        for i in range(1, 5):
            _pull(st, clock); await settle(st)
            assert since(mgr, n).count(nag) == 0, f"pull {i} is silent"
        _pull(st, clock); await settle(st)
        assert since(mgr, n).count(nag) == 1, "the 5th pull speaks"
        _pull(st, clock); _pull(st, clock); await settle(st)
        assert since(mgr, n).count(nag) == 1, "pulls 6 and 7 are silent"
        _pull(st, clock); await settle(st)
        assert since(mgr, n).count(nag) == 2, "the 8th pull speaks"
        # a reload starts the spell over
        st._inject_rx("$ALCD,30,70,0,162,0,*"); st.poll()
        assert st._dry_pulls == 0, "the magazine came back"
        st._inject_rx("$ALCD,0,70,0,162,0,*"); st.poll()
        for i in range(1, 5):
            _pull(st, clock); await settle(st)
            assert since(mgr, n).count(nag) == 2, f"pull {i} of the new spell is silent"
        _pull(st, clock); await settle(st)
        assert since(mgr, n).count(nag) == 3, "the 5th pull of the new spell speaks"
    asyncio.run(go())


def test_the_nag_is_silent_when_the_magazine_is_not_what_stopped_the_round():
    """Every other reason a pull produced nothing -- a dry reserve, an overheat lockout, a stun -- says
    RELOAD would be the wrong instruction. CONTROL: the same nine pulls with reserve and no lockout speak
    three times, so an assertion of silence cannot pass by the pulls simply not landing."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        nag = st.bundle["cues"]["reload_nag"]
        # (a) a dry reserve: nothing to reload TO
        st._inject_rx("$LCD,45,70,0,0,30,90,*")
        st._inject_rx("$ALCD,30,100,0,0,0,*"); st._inject_rx("$ALCD,0,100,0,0,0,*")
        n = mark(mgr)
        for _ in range(9):
            _pull(st, clock)
        await settle(st)
        assert since(mgr, n).count(nag) == 0, "no reserve, no nag"
        # (b) overheated: the lockout is what stopped the round
        st._inject_rx("$ALCD,0,100,0,192,99,*"); st.poll()
        assert st._heat_blocks_fire(), "setup: the lockout is on"
        st._dry_pulls = 0
        n = mark(mgr)
        for _ in range(9):
            _pull(st, clock)
        await settle(st)
        assert since(mgr, n).count(nag) == 0, "an overheated gun is not told to reload"
        assert st._dry_pulls == 0, "and nothing was counted"
        # CONTROL: cooled, with reserve, the same nine pulls nag three times (5, 8, 11)
        clock.advance(S.GunStage.HEAT_STALE_S + 1.0)
        st._inject_rx("$ALCD,0,100,0,192,0,*"); st.poll()
        n = mark(mgr)
        for _ in range(11):
            _pull(st, clock)
        await settle(st)
        assert since(mgr, n).count(nag) == 3, since(mgr, n).count(nag)
    asyncio.run(go())


def test_the_grant_that_fills_the_shield_is_the_shields_online_moment_once():
    """S45 (bench 2026-09-17 step 7): `$LIFE` grants refill the shield and the gun plays nothing for
    it. The grant that reaches the `$PSET` t5 ceiling is the SHIELDS ONLINE moment -- and drops the
    per-grant `shield_up` line on that frame, because the gun plays one clip at a time (F57's rule).
    Tony 2026-09-24 (engine.js `_hpGainMoment`, F478): that moment fires its lights only, never its voice line.
    CONTROL: the grants on the way up still fire `shield_up`, and a spawn (shield always 0) fires neither."""
    async def go():
        st, mgr, clock = mk_gain(max_shield=70)      # S45: a shield ceiling is a host field now, not a free constant

        def onlines(k):
            return sum("pool rise: shield_online" in l["text"] for l in list(st.log)[k:])
        await live(st)
        online, up = st.bundle["cues"]["shield_online"], st.bundle["cues"]["shield_up"]
        assert st.max_shield == 70, "setup: the compiled head arms a shield ceiling"
        n = mark(mgr)
        clock.advance(1.0)
        st._on_rx("$HP,45,70,0,*"); await settle(st)                  # the empty shield a spawn leaves
        assert online not in since(mgr, n) and up not in since(mgr, n), "a spawn is not a recharge"
        clock.advance(1.0)
        quiet_gun(st, clock)                                          # F478: a pool line waits for a silent gun
        n = mark(mgr)
        st._on_rx("$HP,45,70,40,*"); await settle(st)
        assert since(mgr, n).count(up) == 1 and online not in since(mgr, n), "on the way up it is an ordinary grant"
        clock.advance(1.0)
        n = mark(mgr); k = len(st.log)
        st._on_rx("$HP,45,70,70,*"); await settle(st)
        assert onlines(k) == 1, "the grant that reached the ceiling is the moment"
        assert online not in since(mgr, n), "Tony 2026-09-24: its lights only, no voice line"
        assert up not in since(mgr, n), "and not the per-grant line under it"
        clock.advance(1.0)
        k = len(st.log)
        st._on_rx("$HP,45,70,70,*"); await settle(st)
        st._on_rx("$HP,45,70,70,*"); await settle(st)
        assert onlines(k) == 0, "the frames that merely report a full shield are no moment"
        # broken and recharged is its own piece of news
        clock.advance(1.0)
        st._on_rx("$HP,45,70,20,*"); await settle(st)
        clock.advance(1.0)
        k = len(st.log)
        st._on_rx("$HP,45,70,70,*"); await settle(st)
        assert onlines(k) == 1, "the next refill is the moment again"
    asyncio.run(go())


def test_a_game_with_no_shield_ceiling_grants_without_announcing_a_full_charge():
    """`max_shield > 0` is the load-bearing half of the test: with no shield configured, `0 >= 0` would read
    every grant as a completed charge. CONTROL: the same grant on a head that DOES arm a shield is still an
    ordinary `shield_up` until it reaches the ceiling (above)."""
    async def go():
        st, mgr, clock = mk_gain()
        await live(st)
        st.max_shield = 0                                             # a head with no readable `$PSET` shield
        online, up = st.bundle["cues"]["shield_online"], st.bundle["cues"]["shield_up"]
        clock.advance(1.0)
        st._on_rx("$HP,45,70,0,*"); await settle(st)
        clock.advance(1.0)
        quiet_gun(st, clock)                                          # F478: a pool line waits for a silent gun
        n = mark(mgr)
        st._on_rx("$HP,45,70,20,*"); await settle(st)
        assert online not in since(mgr, n), "nothing to fill, nothing to announce"
        assert since(mgr, n).count(up) == 1, "it is still a shield grant"
    asyncio.run(go())


# ======================================================================================================
# S29 -- the shield RECHARGE, mirrored from engine.js `_shieldTick` / `_shieldLoopTick` / `_onHp`
# ======================================================================================================

def mk_shields(**profile):
    """A stage whose game IS the shields preset (armour 0), so `shield_regen_on` is true and the bench can
    rehearse a cycle. Without it nothing ever grants shield and the whole mechanic is unreachable."""
    st, mgr, clock = mk_gain(**profile)
    st.set_profile(shields=True)
    return st, mgr, clock


def shield_cues(st) -> dict[str, str]:
    c = st.bundle["cues"]
    return {k: c[k] for k in ("shield_down", "shield_charging", "shield_online", "shield_loop", "shield_up")}


def grants(mgr, n) -> int:
    # F264 v3: `PROBE_LIFE` (`$LIFE,0,0,0,*`) is ALSO a `$LIFE` frame -- the cure's own dead-gun probe,
    # not a shield grant. Filtered out here (app/test/cues.test.mjs's own `grants()` filters the same
    # frame on the node side), or every heartbeat/spawn probe during a shield test would count as one.
    return len([f for f in since(mgr, n) if f.startswith("$LIFE,") and f != PROBE_LIFE])


async def shield_run(st, mgr, clock, seconds: float) -> None:
    """Advance the clock at the stage server's own cadence. The FAKE GUN answers the `$LIFE` grants itself
    (`fake.FakeTagger`'s `LIFE` handler, token 3: clamp the shield at the `$PSET` ceiling and self-emit `$HP`),
    exactly as the hardware does -- so this drives the clock and nothing else."""
    end = clock.t + seconds
    while clock.t < end - 1e-9:
        clock.advance(min(0.05, end - clock.t))
        st.poll()
        await settle(st)


SHIELD_GRANTS = 4   # S.SHIELD_REGEN_GRANTS (F349: a full pool in this many grants), spelled out so a change fails loudly
SHIELD_LOOP_S_TEST = S.SHIELD_LOOP_S   # the heartbeat period the ordering test makes due by hand


def gun_says(st, frame: str) -> None:
    """F348: a pool frame the test puts in the GUN's mouth, with the fake gun's own pools set to match first. The
    fake's pools are what its later `$LIFE` answers report, so a shield the test breaks must be broken on the fake
    too, or the recharge's first grant would echo the full pool the spawn fill left there."""
    t = frame.split(",")
    for fake in st.mgr.taggers.values():
        fake.hp, fake.armor, fake.shield = int(t[1]), int(t[2]), int(t[3])
    st._on_rx(frame)


async def shielded(st, mgr, clock):
    """Live in a shields game with the shield full, about to lose it."""
    await live(st)
    assert st.shield_regen_on, "setup: this game recharges shields"
    clock.advance(1.0)
    st.poll(); await settle(st)                                  # F348: flush the fake's queued answers (they carry its pools)
    assert st.shield == st.max_shield, "setup: the spawn filled the shield (F348)"
    gun_says(st, f"$HP,30,0,{st.max_shield},*"); await settle(st)
    assert st.shield == st.max_shield, "setup: charged"


def test_f344_every_shields_life_starts_at_full_shield_like_the_phone():
    """F348 (Tony, live match 2026-09-24: "you can die from a couple hits right after spawn"): engine.js ends every
    spawn and revive burst of a shields game with one additive `$LIFE,0,0,<max>,*`, because `$SPAWN` leaves the pool
    at 0 on hardware. The stage writes the same: the T-0 spawn, a timed revive and a station revive all start full,
    say nothing about it, and stay full when spawn protection (t8 and the protection LIGHT) ends.
    CONTROL: the Standard preset (no shield) writes no pool grant at all."""
    async def go():
        st, mgr, clock = mk_shields()
        fill = f"$LIFE,0,0,{st.max_shield},*"
        c = shield_cues(st)
        await st.connect(GUN)
        await st.arm()
        st.bundle["cues"]["countdown"] = ""
        n = mark(mgr)
        await st.spawn(); await settle(st)
        st.poll(); await settle(st)                                # the fake gun's answers reach the stage
        burst = since(mgr, n)
        assert fill in burst and burst.index(fill) > burst.index("$SPAWN,,*"), burst
        assert st.shield == st.max_shield == 105, "the T-0 spawn starts full"
        for station in (None, 1):
            st._on_rx("$HP,0,0,0,*"); await settle(st)
            assert not st.alive, "setup: down"
            m = mark(mgr)
            await st.revive(station=station); await settle(st)
            st.poll(); await settle(st)
            burst = since(mgr, m)
            assert fill in burst and burst.index(fill) > burst.index("$SPAWN,,*"), (station, burst)
            assert st.shield == st.max_shield, f"the revive starts full (station={station})"
            await shield_run(st, mgr, clock, 3.0)                  # past any spawn protection
            assert st.shield == st.max_shield, "and stays full when protection ends"
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 3.0)
        stream = since(mgr, n)
        assert c["shield_online"] not in stream and c["shield_charging"] not in stream, "a spawn fill is not a recharge"
        assert [f for f in stream if f.startswith("$LIFE,") and f != PROBE_LIFE] == [fill] * 3, "one fill per life, no grants"
        # CONTROL: Standard (armour, no shield)
        st2, mgr2, _ = mk_gain()
        await st2.connect(GUN); await st2.arm(); st2.bundle["cues"]["countdown"] = ""
        k = mark(mgr2)
        await st2.spawn(); await settle(st2)
        assert not [f for f in since(mgr2, k) if f.startswith("$LIFE,") and f != PROBE_LIFE], "no pool write without a shield"
    asyncio.run(go())


def test_x3_the_spawn_line_and_the_klaxon_go_before_the_fill_like_the_phone():
    """X3 (integration review 2026-09-24): engine.js writes the fill LAST in the spawn and revive bursts, after the spawn
    line and the klaxon, and `PLAY_GAP_S` keeps their writes apart. The stage writes the same order."""
    async def go():
        st, mgr, clock = mk_shields()
        fill = f"$LIFE,0,0,{st.max_shield},*"
        cues = st.bundle["cues"]
        await st.connect(GUN); await st.arm()
        cues["countdown"] = ""
        n = mark(mgr)
        await st.spawn(); await settle(st)
        burst = since(mgr, n)
        plays = [i for i, f in enumerate(burst) if f.startswith("$PLAY,")]
        # F437 + F416 (2026-10-02): the klaxon and the spawn line are ONE two-slot frame, like engine.js
        kx_id = cues["klaxon"].split(",")[1]
        both = [f for f in burst if f.startswith(f"$PLAY,{kx_id},") and f.split(",")[4]]
        assert len(both) == 1 and cues["klaxon"] not in burst, f"the klaxon and the line in one frame: {burst}"
        assert max(plays) < burst.index(fill), burst
        st._on_rx("$HP,0,0,0,*"); await settle(st)
        m = mark(mgr)
        await st.revive(); await settle(st)
        burst = since(mgr, m)
        plays = [i for i, f in enumerate(burst) if f.startswith("$PLAY,")]
        assert plays and max(plays) < burst.index(fill), burst
    asyncio.run(go())


def test_f437_two_slot_play_mirrors_engine():
    """engine.js `twoSlotPlay`: the same merge and the same refusals."""
    assert S.two_slot_play("$PLAY,U16,4,6,,,,,*", "$PLAY,,4,6,VAI,,,,*") == "$PLAY,U16,4,6,VAI,,,,*"
    assert S.two_slot_play("$PLAY,U16,4,6,VAA,,,,*", "$PLAY,,4,6,VAI,,,,*") is None
    assert S.two_slot_play("$PLAY,U16,4,6,,,,,*", "$PLAY,X1,4,6,VAI,,,,*") is None
    assert S.two_slot_play("$PLAY,U16,4,6,,,,,*", "$PLAY,,4,6,VAI,1,,,*") is None


def test_live_bench_arming_literals_leave_t23_empty():
    root = pathlib.Path(__file__).resolve().parents[2]
    for name in ("mcp/tools/bench_common.py", "mcp/tools/ally_remeasure.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "W71,A10,*" not in source, name
        assert "W71,,*" in source, name


def test_x5_x6_x7_the_pool_repair_keeps_armour_the_fill_and_a_no_shield_grant_like_the_phone():
    """X5: a no-armour game keeps the armour the gun reports. X6: a repair before the fill echo keeps the full shield.
    X7: a shield in a no-shield game is not above its ceiling. Mirrors app/test/shield-spawn.test.mjs."""
    async def go():
        st, mgr, clock = mk_shields()
        await live(st)
        st._arm_pending = None
        st._shield_fill_at = clock()                       # X6: the fill is still in flight
        st.hp, st.armor, st.shield = 90, 20, 0             # X5: armour 20 in a game that arms none
        st._pool_repair = {"life": st._life, "attempts": 0, "due_at": 0.0, "read_at": 0.0, "wrote": False}
        n = mark(mgr)
        st._pool_repair_tick(clock()); await settle(st)
        assert "$LIFE,45,20,105,1,*" in since(mgr, n), since(mgr, n)
        assert not GunStage._pools_over(45, 70, 30, {"hp": 45, "armor": 70, "shield": 0}), "X7: no shield ceiling, no fault"
        assert GunStage._pools_over(45, 70, 130, {"hp": 45, "armor": 70, "shield": 105}), "control: a shield above its ceiling"
    asyncio.run(go())


def test_a_hit_off_a_filled_shield_whose_fill_echo_was_lost_is_a_hit_like_the_phone():
    """Review 2026-10-04 (engine.js `_hpFillCheck`): the gun takes the spawn fill but its `$HP` is lost, so the model
    still holds shield 0. The first hit reports the shield above that. It is a hit measured from the full shield, never a
    "+90" gain, however long after the fill it lands. A 105 hit that breaks the whole filled shield is a hit with the
    break cue. CONTROL: a gun that never took the fill books the hit at what it took and keeps the fill pending.
    Mirrors app/test/shield-spawn.test.mjs."""
    async def go():
        for wait, frame, dmg, broke in ((1.0, "$HP,45,0,90,*", 15, False), (5.5, "$HP,45,0,90,*", 15, False),
                                        (1.0, "$HP,45,0,0,*", 105, True)):
            st, mgr, clock = mk_shields()
            await live(st)
            st._shield_fill_at = clock(); st.shield = 0       # the fill went out; its echo never arrived
            clock.advance(wait)
            k = len(st.log)
            st._on_rx(f"$HIR,4,0,19,2,{dmg},0,3,*"); st._on_rx(frame); await settle(st)
            logs = [l["text"] for l in list(st.log)[k:]]
            assert st._last_dmg_hit_at == clock(), (wait, frame, logs)
            assert not any("pool rise" in t for t in logs), logs
            assert st._shield_fill_at == 0.0 and st._shield_down is broke, (wait, frame)
        st, mgr, clock = mk_shields()
        await live(st)
        st._shield_fill_at = clock(); st.shield = 0
        clock.advance(1.0)
        st._on_rx("$HIR,4,0,19,2,15,0,3,*"); st._on_rx("$HP,30,0,0,*"); await settle(st)
        assert st.hp == 30 and st._last_dmg_hit_at == clock(), "the hit is booked from the pools the stage held"
        assert st._shield_fill_at != 0.0, "the fill is still pending"
    asyncio.run(go())


def test_the_fill_check_counts_only_an_unpaired_damaging_word_like_the_phone():
    """Polish r1 (engine.js `_hpFillCheck`, `_unpairedWord`). With the fill write lost (gun shield 0, fill pending):
    R2, a hit of 9 then a recharge grant's echo inside 1 s, and R3, a hit of 40 then a heal of 40, are no phantom hits;
    a shield GRANT word is no damage. L6: a shield rise with no word answers the fill as reported; health falling with
    no word (our poison tick) is measured from the full shield; a non-damaging word alone (`_hir_word`) counts for
    nothing. Mirrors app/test/shield-spawn.test.mjs."""
    async def pending():
        st, mgr, clock = mk_shields()
        await live(st)
        st._shield_fill_at = clock(); st.shield = 0
        clock.advance(1.0)
        return st, clock

    async def go():
        # R2
        st, clock = await pending()
        st._on_rx("$HIR,4,0,19,2,9,0,3,*"); st._on_rx("$HP,36,0,0,*"); await settle(st)
        hit_at = st._last_dmg_hit_at
        clock.advance(0.3)
        st._on_rx("$HP,36,0,27,*"); await settle(st)
        assert st._last_dmg_hit_at == hit_at and st.shield == 27 and st._shield_fill_at == 0.0, "R2: the grant echo is no hit"
        # R3
        st, clock = await pending()
        st._on_rx("$HIR,4,0,19,2,40,0,3,*"); st._on_rx("$HP,5,0,0,*"); await settle(st)
        hit_at = st._last_dmg_hit_at
        clock.advance(0.3)
        st._on_rx("$HP,45,0,0,*"); await settle(st)
        assert st._last_dmg_hit_at == hit_at and st.hp == 45 and st._shield_fill_at != 0.0, "R3: the heal is no hit"
        # a shield GRANT word (fn 11)
        st, clock = await pending()
        st.bundle["head"] = [*st.bundle["head"], "$SIR,7,0,,11,0,0,1,,*"]; st._sir_fns_for = None
        st._on_rx("$HIR,4,7,19,2,20,0,0,*"); st._on_rx("$HP,45,0,20,*"); await settle(st)
        assert st._last_dmg_hit_at is None and st.shield == 20, "a grant word is no damage"
        # L6: a rise with no word is the fill's own answer, taken as reported
        st, clock = await pending()
        st._on_rx("$HP,45,0,105,*"); await settle(st)
        assert st.shield == 105 and st._shield_fill_at == 0.0 and st._last_dmg_hit_at is None
        # L6: health fell with no word: measured from the full shield (5 damage, not a +100 gain)
        st, clock = await pending()
        k = len(st.log)
        st._on_rx("$HP,40,0,105,*"); await settle(st)
        logs = [l["text"] for l in list(st.log)[k:]]
        assert any("measured from the full shield" in t for t in logs) and not any("pool rise" in t for t in logs), logs
        # L6: a non-damaging word alone counts for nothing (no `_hir_word` fallback)
        st, clock = await pending()
        st._hir_word = {"num": 19, "team": 2, "at": clock(), "seq": 99, "no_pool": True}
        st._on_rx("$HP,45,0,90,*"); await settle(st)
        assert st._last_dmg_hit_at is None and st.shield == 90, "the rise is the fill answer, not a hit"
    asyncio.run(go())


def test_f344_the_spawn_fill_switch_matches_the_phone():
    js = _ENGINE_JS.read_text(encoding="utf-8")
    assert f"export const SPAWN_SHIELD_FULL = {'true' if S.SPAWN_SHIELD_FULL else 'false'};" in js
    assert "SHIELD_FILL_ECHO_MS" not in js and not hasattr(S, "SHIELD_FILL_ECHO_S"), "review 2026-10-04: the fill has no time limit"


def test_f345_a_recharge_writes_a_few_large_grants_and_no_readout_like_the_phone():
    """F349 (field 2026-09-24): a 105 recharge was 11 grants with a readout step or blink behind each, and SHIELDS
    ONLINE queued behind them. The stage writes what the phone does: SHIELD_REGEN_GRANTS grants and no readout
    write on the gun while the recharge runs."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 5.0)
        w = since(mgr, n)
        assert any("pool rise: shield_online" in l["text"] for l in st.log), "SHIELDS ONLINE (its lights only, F478)"
        c = w.index(st.bundle["cues"]["shield_charging"])
        last_grant = max(i for i, f in enumerate(w) if f.startswith("$LIFE,0,0,") and f != S.PROBE_LIFE)
        during = w[c:last_grant + 1]
        assert len(during) <= S.SHIELD_REGEN_GRANTS + 2, during
        assert not [f for f in during if f.startswith("$GLED,")], f"no readout write during the recharge: {during}"
        assert st.shield == st.max_shield
    asyncio.run(go())


def test_the_recharge_constants_match_the_phone():
    """The recharge numbers are contract constants now (engine tunables), so the phone and the stage cannot differ."""
    assert S.SHIELD_REGEN_GRANTS == SHIELD_GRANTS


def test_break_heartbeat_refill_online_is_the_whole_cycle():
    """S29 (Tony 2026-09-18, "shields also never recharged"): nothing granted shield, so no cue below could
    be benched at all. CONTROL: the per-grant `shield_up` line fires for NO part of a refill -- twelve of them
    over a 4 s refill would cut each other off -- and the heartbeat stops on the frame the refill starts."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        quiet_gun(st, clock)                                            # F478: the spawn line (a random take) has played
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)                  # the shield takes a hit all the way through
        assert since(mgr, n).count(c["shield_down"]) == 1, "the break speaks"
        assert c["shield_loop"] not in since(mgr, n), "the heartbeat does not land under the break cue"
        # F478 (engine.js `_shieldLoopTick`, C3): a beat never starts while the gun model still holds a clip, so the
        # first one waits for the break cue's own clip, which is longer than the period.
        break_s = S._clip_ms_s(c["shield_down"])
        assert break_s > S.SHIELD_LOOP_S, "setup: the break cue outlasts one period"

        def on_tick(t: float) -> float:   # the first `shield_run` tick (50 ms) at or after `t`
            return math.ceil(round(t / 0.05, 6)) * 0.05
        first = on_tick(break_s)
        await shield_run(st, mgr, clock, first - 0.05)
        assert c["shield_loop"] not in since(mgr, n), "no beat while the break cue still sounds"
        await shield_run(st, mgr, clock, 0.05)
        assert since(mgr, n).count(c["shield_loop"]) == 1, "one heartbeat, once the break cue has played"
        await shield_run(st, mgr, clock, on_tick(first + S.SHIELD_LOOP_S) - first)
        assert since(mgr, n).count(c["shield_loop"]) == 2, "and it keeps time"
        assert grants(mgr, n) == 0, "nothing granted before the delay is up"
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 3.0)
        stream = since(mgr, n)
        assert stream.count(c["shield_charging"]) == 1, "the refill announces itself once"
        after = stream[stream.index(c["shield_charging"]):]
        assert c["shield_loop"] not in after, "the heartbeat stops the moment the recharge starts"
        # EXACTLY the beats the timing predicts, not "at least". `>=` let a heartbeat written in the SAME tick as
        # `shield_charging` pass, because it lands just before it in the stream and the slice above cannot see it.
        # F478 (engine.js `_shieldTick`): the first beat follows the break cue's clip, then one a period, and a beat
        # that would still be sounding when the refill starts is not begun.
        beats, t = 0, first
        while t + S.SHIELD_LOOP_S <= S.SHIELD_REGEN_DELAY_S:
            beats += 1
            t = on_tick(t + S.SHIELD_LOOP_S)
        assert stream.count(c["shield_loop"]) == beats, (stream.count(c["shield_loop"]), beats)
        assert st.shield == st.max_shield, "the pool came back"
        assert c["shield_online"] not in stream, "Tony 2026-09-24 (engine.js): SHIELDS ONLINE is its lights only"
        assert sum("pool rise: shield_online" in l["text"] for l in st.log) == 1, "and the moment fires once"
        assert c["shield_up"] not in stream, "never the per-grant line"
        # CEILING, not floor division (S45: the Shields preset's 105 is not a multiple of the 10-point
        # step) -- the last grant overshoots and the firmware clamps at the $PSET ceiling, so a pool
        # that does not divide evenly still needs one more grant than a floor would count.
        assert grants(mgr, n) == SHIELD_GRANTS, "exactly the grants a full pool needs"
        n2 = mark(mgr)
        await shield_run(st, mgr, clock, 4.0)
        assert grants(mgr, n2) == 0 and c["shield_online"] not in since(mgr, n2), "and it stops once the gun says full"
    asyncio.run(go())


def test_damage_restarts_the_clock_and_abandons_a_refill_already_running():
    """The shield comes back only when you break contact -- Callsign's own rule
    (`DetectRecoverShieldCommand._lastHitTime`). CONTROL: the same wait with no hit in it does refill."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S - 1.0)
        assert grants(mgr, n) == 0, "setup: nearly there"
        gun_says(st, "$HP,25,0,0,*"); await settle(st)                  # hit again
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S - 1.0)
        assert grants(mgr, n) == 0, "the hit put the whole delay back"
        await shield_run(st, mgr, clock, 2.0)
        assert grants(mgr, n) > 0, "and it starts once the new quiet window is served"
        # a hit MID-refill abandons it, and the next refill announces itself again
        n2 = mark(mgr)
        st._on_rx(f"$HP,20,0,{max(0, st.shield - 20)},*"); await settle(st)
        await shield_run(st, mgr, clock, 2.0)
        assert grants(mgr, n2) == 0, "the refill stopped"
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 3.0)
        assert since(mgr, n2).count(c["shield_charging"]) == 1, "the next refill is its own piece of news"
        assert st.shield == st.max_shield
    asyncio.run(go())


def test_a_stand_down_mid_refill_re_earns_the_delay_and_never_announces_twice():
    """Polish review 2026-09-18. The stand-down abandons a running refill, and the comment beside it says the
    refill "re-earns its delay once the player is back". It did not: `_shield_quiet_at` was left where it was,
    so the next tick found the delay long since served, started again, and said `shield_charging` a SECOND
    time for one refill. A stun, a resync, a reconcile and a BLE blip are all ordinary mid-match events."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 0.6)
        assert since(mgr, n).count(c["shield_charging"]) == 1, "setup: a refill is running"
        assert 0 < st.shield < st.max_shield, f"setup: part way up ({st.shield})"
        n2 = mark(mgr)
        st.config["stun"] = {"duration_s": 1}   # the EMP cell, so `_stun` is a stun and not a no-op. Short, so the
        #                                       window below is the RESTAMPED one and not the original serving out.
        st._stun(); await settle(st)
        assert st.stunned is not None, "setup: stunned"
        await shield_run(st, mgr, clock, 0.5)
        assert grants(mgr, n2) == 0, "setup: a disarmed gun is not granted to"
        n_expiry = mark(mgr)
        clock.advance(st.stun_s + 0.1); st.poll(); await settle(st)
        assert st.stunned is None, "setup: the stun has expired"
        # F678: the stun clip X17 (7.9 s) outlasts the 1 s stun, so the expiry stops it (cues.test.mjs, the same case)
        assert since(mgr, n_expiry).count(S.PLAYX) == 1, f"the expiry stops the stun clip: {since(mgr, n_expiry)}"
        n3 = mark(mgr)
        await shield_run(st, mgr, clock, 1.5)
        assert grants(mgr, n3) == 0, "the refill must serve a fresh quiet window, not resume on the next tick"
        assert c["shield_charging"] not in since(mgr, n3), "one refill is one piece of news"
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 3.0)
        # F678: with X17 stopped at the expiry the gun is quiet when this refill starts, so its line is said inside the
        # 1.5 s status TTL (cues.test.mjs, the same case on the phone)
        assert since(mgr, n3).count(c["shield_charging"]) == 1, "the refill after the new quiet is said: the stun clip was stopped"
    asyncio.run(go())


def test_the_heartbeat_follows_the_pool_and_stops_when_the_refill_gives_up():
    """Two latches, both wrong in the same place. `_shield_down` means "it BROKE this life", which is right for
    the break cue and wrong for the heartbeat: a hit that abandons a refill half way up leaves 40 of 70 on the
    pool and the gun went on saying the shield was gone. And a refill that GAVE UP is one nothing can fix, so
    replaying the clip every 1.94 s for the rest of the life is noise (polish review 2026-09-18)."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 0.9)
        assert 0 < st.shield < st.max_shield, f"setup: part way up ({st.shield})"
        n = mark(mgr)
        gun_says(st, f"$HP,20,0,{st.shield},*"); await settle(st)     # a hit on HEALTH: the shield stays up
        await shield_run(st, mgr, clock, 6.0)
        assert c["shield_loop"] not in since(mgr, n), "the shield is not GONE, so nothing may say it is"
        # ...and once the cap gives up on a gun that never reports full, the heartbeat stops with it.
        st2, mgr2, clock2 = mk_shields()
        await shielded(st2, mgr2, clock2)
        c2 = shield_cues(st2)
        clock2.advance(1.0)
        st2._shield_quiet_at = clock2.t - S.SHIELD_REGEN_DELAY_S
        st2._prev_shield = st2.shield
        st2.shield = 0; st2._shield_down = True; st2._shield_gave_up = True
        n2 = mark(mgr2)
        await shield_run(st2, mgr2, clock2, 20.0)
        assert c2["shield_loop"] not in since(mgr2, n2), \
            "a refill nothing can fix must not replay the clip for the rest of the life"
    asyncio.run(go())


def test_f439_no_heartbeat_while_the_low_health_line_waits():
    """F439 (brx1 bench 2026-10-02, UNPROVEN): a beat went out in the same instant as the low-health alert and
    played after the death scream. engine.js `_shieldLoopTick` holds the beat while the line waits; so does the
    stage. CONTROL: the same due beat goes out once nothing waits."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)                  # the shield breaks: the heartbeat runs
        st._pending_hurt_write = True                                   # the critical line waits in its hold
        n = mark(mgr)
        await shield_run(st, mgr, clock, 2.5)                           # a beat falls due (SHIELD_LOOP_S) in here
        assert c["shield_loop"] not in since(mgr, n), "no beat while the critical line waits"
        st._pending_hurt_write = False
        await shield_run(st, mgr, clock, 1.0)
        assert since(mgr, n).count(c["shield_loop"]) == 1, "CONTROL: the beat goes out once nothing waits"
    asyncio.run(go())


def test_an_ordinary_game_never_grants_and_a_dead_gun_is_not_refilled():
    """The ARMOUR is the opt-in, not the ceiling (S45): `health.max_shield` is a real host field now,
    so a host can arm a non-zero shield BESIDE ordinary armour (Advanced) -- and that alone must not
    start the mechanic. Only an armour-0 game (`shield_regen_on`) does. Used to be provable only by a
    constant every compiled head armed whether the game wanted shields or not (`$PSET` t5 = 70,
    unconditionally, before this field existed); that "for free" ceiling is gone -- Standard now ships
    0 -- so this rehearses the harder case, a real ceiling that still does not opt in."""
    async def go():
        st, mgr, clock = mk_gain(max_shield=70)      # 45 HP + 70 armour + a shield ceiling: still not a shields game
        await live(st)
        assert st.max_shield == 70 and not st.shield_regen_on, "a non-zero shield beside armour does not opt in"
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,45,70,0,*"); await settle(st)
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S * 2)
        assert grants(mgr, n) == 0, "no $LIFE beside armour, ceiling or not"
        # ...and the actual default (Standard: 45/70/0, no shield at all) is silent for the trivial reason too
        st0, mgr0, clock0 = mk_gain()
        await live(st0)
        assert st0.max_shield == 0 and not st0.shield_regen_on, "Standard ships no shield ceiling at all"
        # ...and in a shields game, a DEAD gun is not refilled either
        st2, mgr2, clock2 = mk_shields()
        await shielded(st2, mgr2, clock2)
        c = shield_cues(st2)
        clock2.advance(1.0)
        gun_says(st2, "$HP,30,0,0,*"); await settle(st2)
        n2 = mark(mgr2)
        gun_says(st2, "$HP,0,0,0,*"); await settle(st2)
        assert not st2.alive, "setup: dead"
        await shield_run(st2, mgr2, clock2, S.SHIELD_REGEN_DELAY_S * 2)
        assert grants(mgr2, n2) == 0, "nothing is granted to a dead gun"
        # ...nor to a STUNNED one: it is disarmed, and a write there fights the stun restore
        await st2.revive(); await settle(st2)
        gun_says(st2, "$HP,30,0,0,*"); await settle(st2)
        st2.set_profile(stun=60)
        st2._stun(); await settle(st2)
        assert st2.stunned, "setup: stunned"
        n_stun = mark(mgr2)
        await shield_run(st2, mgr2, clock2, S.SHIELD_REGEN_DELAY_S * 2)
        assert grants(mgr2, n_stun) == 0, "nothing is granted to a disarmed gun"
        st2._stun_restore("test"); await settle(st2)
        assert c["shield_loop"] not in since(mgr2, n2), "and the heartbeat stopped with the life"
        # ...and a FRESH life reports shield 0 without ever having crossed it, which is not a break
        await st2.revive(); await settle(st2)
        n3 = mark(mgr2)
        clock2.advance(1.0)
        gun_says(st2, "$HP,30,0,0,*"); await settle(st2)
        assert c["shield_down"] not in since(mgr2, n3), "a shield that STARTS at 0 never crossed 0"
        await shield_run(st2, mgr2, clock2, 2.5)
        assert c["shield_loop"] not in since(mgr2, n3), "so a fresh life does not heartbeat" 
    asyncio.run(go())


def test_a_gun_that_never_reports_full_is_granted_at_a_capped_number_of_times():
    """A refill drives off the gun's `$HP`, so a gun that never reports full would be written at forever.
    CONTROL: the cap STICKS -- clearing the refill alone let the next tick start a fresh counter, so the cap
    counted to ten and began again. A hit earns another go; silence does not."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        await settle(st)
        n = mark(mgr)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)
        # The gun's OWN ceiling is 0, so every grant lands and the pool still never reaches the 70 the head
        # says it has. That is the cap's second case verbatim: the ceiling is not what the head said.
        mgr.taggers[GUN].cfg_shield = 0
        cap = SHIELD_GRANTS + S.SHIELD_REGEN_MAX_GRANTS_SLACK
        await shield_run(st, mgr, clock, S.SHIELD_REGEN_DELAY_S + 20.0)
        assert grants(mgr, n) == cap, f"a full pool of grants plus the slack, then it gives up ({cap})"
        n2 = mark(mgr)
        await shield_run(st, mgr, clock, 20.0)
        assert grants(mgr, n2) == 0, "and it does not start again on its own"
    asyncio.run(go())


def test_no_heartbeat_is_written_in_the_same_tick_the_recharge_starts():
    """The ordering inside `_shield_tick`, pinned on its own and deterministically: BOTH the heartbeat and the
    refill are made due at the same instant, and `_shield_tick` is called once at it. The refill wins that
    tick. Driving this through the clock cannot pin it -- with the default period a beat is never due at the
    refill instant, and at any period the two land on adjacent 50 ms steps rather than the same one.

    CONTROL: the second call, with only the heartbeat due, does write one -- so this cannot pass by the
    heartbeat being broken outright."""
    async def go():
        st, mgr, clock = mk_shields()
        await shielded(st, mgr, clock)
        c = shield_cues(st)
        clock.advance(1.0)
        gun_says(st, "$HP,30,0,0,*"); await settle(st)                # the shield breaks
        assert st._shield_down, "setup: the shield is down"
        quiet_gun(st, clock)                                          # F478: the break cue has played (C3: no beat over a clip)
        now = st.now()
        st._shield_quiet_at = now - S.SHIELD_REGEN_DELAY_S         # the refill is due NOW
        st._shield_loop_at = now - SHIELD_LOOP_S_TEST              # ...and so is a heartbeat
        n = mark(mgr)
        st._shield_tick(now); await settle(st)
        wrote = since(mgr, n)
        assert c["shield_charging"] in wrote, "the refill starts"
        assert c["shield_loop"] not in wrote, f"and the heartbeat does NOT go out under it: {wrote}"
        # CONTROL: with the refill NOT due, the same moment does write a heartbeat
        st2, mgr2, clock2 = mk_shields()
        await shielded(st2, mgr2, clock2)
        clock2.advance(1.0)
        gun_says(st2, "$HP,30,0,0,*"); await settle(st2)
        quiet_gun(st2, clock2)                # F478: let the break cue play out (C3: no beat while the gun holds a clip)
        now2 = st2.now()
        st2._shield_loop_at = now2 - SHIELD_LOOP_S_TEST
        n2 = mark(mgr2)
        st2._shield_tick(now2); await settle(st2)
        assert c["shield_loop"] in since(mgr2, n2), "control: a heartbeat alone is written"
    asyncio.run(go())


# ======================================================================================================
# A65 (F354) -- a lost damaging hit with only a no-pool word fresh credits that word's TEAM, as engine.js `_death`
# ======================================================================================================
def test_a65_a_lost_damaging_hit_credits_the_team_of_the_fresh_no_pool_word():
    """engine.js `_death` `teamCredit`: no fresh damaging word, and the killing source (the last hit, else the raw
    latch) is a no-pool word, so the death names that word's team and no player. Controls: a damaging word keeps
    its player (no team credit), and our own team's no-pool word credits nobody."""
    emp = "$SIR,8,0,,23,0,0,1,,*"            # compile.py `_with_stun_row`: <8,0> moves no pool

    async def death_after(*frames) -> int | None:
        st, mgr, clock = mk_hill(tid=1, mode="tdm", station_source=None)   # F535: the three-team roster, not a hill
        await in_play(st)
        st.bundle = {**st.bundle, "head": [*st.bundle["head"], emp],
                     "sir_pool": [[*take, emp] for take in (st.bundle.get("sir_pool") or [])]}
        for f in frames:
            if isinstance(f, float):
                clock.advance(f)                 # seconds, the stage's unit
                continue
            mgr.sessions["stage"].record("rx", f)
            st.poll(); await settle(st)
        assert not st.alive, "control: the $HP,0 killed the player"
        return st.team_credit_tid

    async def go():
        assert await death_after("$HIR,0,8,5,2,0,0,0,*", "$HP,0,0,0,*") == 2, "the enemy EMP's team gets the kill"
        assert await death_after("$HIR,0,1,5,2,45,0,0,*", "$HP,0,0,0,*") is None, "a damaging word keeps its player"
        assert await death_after("$HIR,0,1,5,2,45,0,0,*", "$HIR,0,8,6,2,0,0,0,*", "$HP,0,0,0,*") is None, \
            "F354: a no-pool word after a fresh damaging one does not take the kill"
        assert await death_after("$HIR,0,8,5,1,0,0,0,*", "$HP,0,0,0,*") is None, "our own team's EMP credits nobody"
        # past the 1000 ms hit gate, inside DEATH_LATCH_MS: no hit is booked, and the raw latch alone names the team
        assert await death_after("$HIR,0,8,5,2,0,0,0,*", 1.5, "$HP,0,0,0,*") == 2, "the raw-latch-only path"
        assert await death_after("$HIR,0,8,5,2,0,0,0,*", 2.5, "$HP,0,0,0,*") is None, "control: a stale latch credits nobody"
        assert await death_after("$HIR,0,8,5,3,0,0,0,*", "$HP,0,0,0,*") is None, "a team not on the roster credits nobody"
    asyncio.run(go())


def test_encode_advert_uuid_rejects_an_unknown_role_with_value_error():
    for bad in (0, 7, "bogus", ""):
        try:
            encode_advert_uuid(bad)
        except ValueError:
            continue
        raise AssertionError(f"role {bad!r} should raise ValueError")


def test_no_gunstage_method_is_defined_twice():
    """Python keeps the LATER `def` of a name, so a duplicated block silently kills the earlier copy (a merge once
    left ~3,400 duplicated lines in the class, and a new method was dead code)."""
    import ast
    tree = ast.parse((_pathlib.Path(__file__).resolve().parents[1] / "brx_mcp" / "stage" / "stage.py").read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GunStage")
    seen: dict[str, int] = {}
    for n in cls.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seen[n.name] = seen.get(n.name, 0) + 1
    dup = sorted(k for k, v in seen.items() if v > 1)
    assert not dup, f"defined more than once in GunStage: {dup}"


def test_button_bindings_follow_the_selected_slot_and_preserve_holds():
    """Every write preserves phone ownership, including old compiled trigger rows."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        st.active_slot = 1
        rows = ["$BMAP,0,0,,,,,*", "$BMAP,1,99,,,,,*", "$BMAP,1,97,,,,,*",
                "$BMAP,0,98,,,,,*", "$BMAP,2,1,,,,,*"]
        n = mark(mgr)
        await st.write(rows, "binding test")
        assert since(mgr, n) == ["$BMAP,0,1,,,,,*", "$BMAP,1,98,,,,,*", "$BMAP,1,97,,,,,*",
                                "$BMAP,0,98,,,,,*", "$BMAP,2,1,,,,,*"]
        for owner in ("weapon", "swap", "reload"):
            st._trigger_pending = {"at": clock.t, "due": clock.t + 1} if owner == "weapon" else None
            st._bind_due = {"slot": 1, "at": clock.t + 1, "life": st._life_queued} if owner == "swap" else None
            st.reloading = {"soft": True} if owner == "reload" else None
            n = mark(mgr)
            await st.write(["$BMAP,0,0,,,,,*"], "binding hold test")
            assert since(mgr, n) == ["$BMAP,0,98,,,,,*"], owner
        st._trigger_pending = None; st._bind_due = None; st.reloading = None
    asyncio.run(go())


def test_relink_restores_the_selected_trigger_with_or_without_a_respawn_profile():
    """A drop during a swap cannot leave the trigger held after relink."""
    async def go():
        for profile in (True, False):
            st, mgr, clock = mk_reload()
            await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
            st._on_rx("$BUT,1,1,*")
            await settle(st)
            assert st.active_slot == 1 and st._bind_due
            await st.disconnect()
            assert st._bind_due is None
            if not profile:
                st.bundle.pop("respawn_profile", None)
            await st.connect(GUN)
            assert "$BMAP,0,1,,,,,*" in tx(mgr), profile
    asyncio.run(go())


def test_a_new_life_clears_the_soft_reload_before_writing_its_trigger():
    """An old phone reload must not rewrite a new life's live trigger as held."""
    async def go():
        for revive in (False, True):
            st, mgr, clock = mk_reload()
            await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
            clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
            await flush_fake_ammo(st, mgr)
            st.active_slot = 1
            st._publish_ammo(1, 2, 20)
            st._reload_pulled(); await settle(st)
            assert st.reloading and st.reloading["soft"]
            n = mark(mgr)
            if revive:
                await st.revive(station=1)
            else:
                await st.spawn()
            await settle(st)
            bindings = [f for f in since(mgr, n) if f.startswith("$BMAP,0,")]
            assert bindings and bindings[-1] == "$BMAP,0,0,,,,,*", bindings
            assert st.reloading is None and st._lever_part("undo") is None
    asyncio.run(go())


def test_a_disconnect_ends_the_soft_reload_before_relink_binds_the_trigger():
    """The phone's dropped reload cannot hold the trigger after reconnecting."""
    async def go():
        st, mgr, clock = mk_reload()
        await st.connect(GUN); await st.arm(); await st.spawn(); await settle(st)
        clock.advance(S.GUN_SPAWN_WAIT_S + S.GUN_SPAWN_AIR_S)   # past the gun's spawn wait (emulator 2026-11-09, SR23): the lever works
        await flush_fake_ammo(st, mgr)
        st.active_slot = 1
        st._publish_ammo(1, 2, 20)
        st._reload_pulled(); await settle(st)
        assert st.reloading and st.reloading["soft"]
        await st.disconnect()
        assert st.reloading is None and st.reload_outcome["why"] == "dropped"
        await st.connect(GUN)
        assert "$BMAP,0,1,,,,,*" in tx(mgr)
    asyncio.run(go())

