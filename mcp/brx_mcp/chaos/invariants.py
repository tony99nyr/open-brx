"""The built-in chaos invariants. Each one runs after every step of every scenario (or once at the end,
`when="end"`), and raises `InvariantError` on a breach.

Most of them compare MC's scorer with the `Ledger`, the independent record of what the field emitted.
A fact counts as DELIVERED once its node has had it acknowledged (it has left the node's ring).

To add one: write a function (world) -> None here, decorate it with `@invariant("name")`, and raise
`InvariantError(name, message)` with the evidence. It then applies to every scenario.
"""
from __future__ import annotations

from collections import Counter
import json
import re
from typing import NoReturn

from .match_access import match_scorer
from ..mc.types import AWARDS, CLOCK_TIE_MS, MEDALS, MULTI_KILL_MS, OWNERSHIP_SCORED_MODES
from .registry import InvariantError, invariant
from .world import World

# Every phase change a running Session may make by itself or on an operator action. `resume` is the
# restart path: a new process comes back in the phase the old one was in (or in RECAP, when the
# match ended while MC was down).
LEGAL = {
    ("muster", "build"), ("muster", "kit"), ("muster", "lobby"), ("build", "kit"), ("build", "lobby"),
    ("kit", "lobby"), ("lobby", "kit"), ("kit", "build"), ("lobby", "build"), ("build", "muster"),
    ("kit", "armed"), ("lobby", "armed"), ("armed", "live"), ("armed", "lobby"),
    ("armed", "recap"), ("live", "recap"), ("armed", "kit"), ("live", "kit"),
    ("recap", "muster"), ("recap", "build"), ("recap", "kit"), ("recap", "lobby"),
}
# The pre-match phases. Restore does not keep them: a restart in any of them boots in MUSTER (A46 (2)).
PRE_MATCH = ("muster", "build", "kit", "lobby")
# Fact types MC stores but never feeds to the scorer (A47 operator_result, A56 pickup).
UNSCORED = ("operator_result", "pickup")


def _fail(name: str, msg: str) -> NoReturn:
    raise InvariantError(name, msg)


def _current(world: World):
    sc = match_scorer(world.session)
    if sc is None:
        return None, []
    # A47/A56: an `operator_result` or a `pickup` is stored and never reaches the scorer (`Session.ingest`),
    # so it is not a scored fact and has no place in the scorer's dedup set or its counts.
    return sc, [f for f in world.ledger.delivered(world.nodes, sc.match_id) if f[2].get("type") not in UNSCORED]


def _post_end_keys(sc) -> set[tuple[str, int]]:
    return {(nid, int(ev.get("seq"))) for nid, ev, _t in sc.post_end if ev.get("seq") is not None}


def _eff_t(e: dict, ev: dict) -> int:
    """The time a tapped fact is scored at (contracts §7/A4.7): a re-based batch, a synced node's own `t`,
    else the time MC received it."""
    if e["rebase"] is not None:
        return int(ev.get("t", e["t_recv"])) + e["rebase"]
    if e["synced"] and not e.get("stepped"):
        return int(ev.get("t", e["t_recv"]))
    return int(e["t_recv"])


def _friendly(world: World, killer: str | None, victim: str) -> bool:
    return (killer is not None and world.scenario.mode != "ffa"
            and world.team_of(killer) == world.team_of(victim))


def taken_facts(world: World, sc) -> list[dict]:
    """The facts ONE scorer took, in the order it took them, each judged by the ledger and the tap alone
    (never by MC's `post_end` list): {key, ev, kind, pid, killer, t, synced, suppress, status}.

    `status` is "after_end" (its effective t is past the scorer's end_t at that call), "frozen" (a team
    kill that reached MC after the frag-cap whistle, F356: the victim's death stands, the killer's -1 does
    not) or "scored". A duplicate, a stale-match fact and a fact MC could not bind (`ignored`) are left out:
    those verdicts are dedup and binding, which other invariants check."""
    num_pid = world.num_to_pid()
    out: list[dict] = []
    for e in world.ingests.get(id(sc), []):
        if e["result"] in ("dup", "parked", "ignored") or not isinstance(e["ev"], dict):
            continue
        key = (e["node_id"], e["seq"])
        ev = world.ledger.facts.get(key, e["ev"]) if e["seq"] is not None else e["ev"]
        kind = ev.get("type")
        if kind == "possession":
            continue
        pid = str(ev.get("player_id"))
        killer = num_pid.get(int(ev.get("shooter_num", 0) or 0)) if kind == "death" else None
        if killer == pid:
            killer = None
        t = _eff_t(e, ev)
        if e.get("end_t") is not None and t > e["end_t"]:
            status = "after_end"
        elif (kind == "death" and _friendly(world, killer, pid) and e.get("cap_recv") is not None
              and e["t_recv"] > e["cap_recv"]):
            status = "frozen"
        else:
            status = "scored"
        out.append({"key": key, "ev": ev, "kind": kind, "pid": pid, "killer": killer, "t": t,
                    "synced": e["synced"], "suppress": e["suppress"] or not e["synced"], "status": status})
    return out


def _frozen_keys(world: World, sc) -> set[tuple[str, int]]:
    return {f["key"] for f in taken_facts(world, sc) if f["status"] == "frozen"}


def _expected(world: World, sc, facts):
    """What the credited facts add up to, player by player, by the ledger's account.

    A team kill frozen out after the frag-cap whistle (F356, integration review 2) is still the victim's
    death: it counts as a death and as a (victim, killer) kill record, but the killer's -1 does not count."""
    num_pid = world.num_to_pid()
    post = _post_end_keys(sc)
    frozen = _frozen_keys(world, sc)
    kills: Counter = Counter()
    deaths: Counter = Counter()
    kill_pairs: Counter = Counter()
    groups: dict[str, set] = {}
    ungrouped: Counter = Counter()
    for nid, seq, ev in facts:
        victim = ev.get("player_id")
        shooter = num_pid.get(int(ev.get("shooter_num", 0) or 0))
        if shooter == victim:
            shooter = None
        if (nid, seq) in frozen and ev.get("type") == "death":
            deaths[victim] += 1
            kill_pairs[(victim, shooter)] += 1
            continue
        if (nid, seq) in post:
            continue
        friendly = _friendly(world, shooter, victim)
        if ev.get("type") == "death":
            deaths[victim] += 1
            kill_pairs[(victim, shooter)] += 1
            if shooter:
                kills[shooter] += -1 if friendly else 1
        elif ev.get("type") == "hit_taken" and shooter and not friendly:
            g = ev.get("shot_group")
            if g is None:
                ungrouped[shooter] += 1
            else:
                groups.setdefault(shooter, set()).add((victim, str(g)))
    hits = Counter({pid: len(s) for pid, s in groups.items()}) + ungrouped
    return kills, deaths, hits, kill_pairs


def _credit_team(world: World, ev: dict, victim: str) -> str | None:
    """A65 (F354), by the ledger's rule: a `credit: "team"` death with no player behind it, in a team mode, credits
    the rostered team its `shooter_team` names, unless that is the victim's own team."""
    if ev.get("type") != "death" or ev.get("credit") != "team" or world.scenario.mode == "ffa":
        return None
    if int(ev.get("shooter_num", 0) or 0) != 0:
        return None
    team = next((t["team_id"] for t in world.session.teams if int(t["tid"]) == int(ev.get("shooter_team", -1))), None)
    return team if team is not None and team != world.team_of(victim) else None


def _team_credits(world: World, sc, facts) -> Counter:
    """A65: the team-only kills the delivered facts give each team (after-the-whistle facts give none)."""
    post = _post_end_keys(sc)
    out: Counter = Counter()
    for nid, seq, ev in facts:
        if (nid, seq) not in post and (team := _credit_team(world, ev, str(ev.get("player_id")))) is not None:
            out[team] += 1
    return out


@invariant("kills_credited_once")
def kills_credited_once(world: World) -> None:
    """Every delivered death is credited exactly once: it is either on the board or parked as an
    after-the-whistle fact, never both, never neither, and never twice."""
    sc, facts = _current(world)
    if sc is None:
        return
    _k, _d, _h, pairs = _expected(world, sc, facts)
    got = Counter((k["victim"], k["killer"]) for k in sc.kills)
    if got != pairs:
        _fail("kills_credited_once", f"MC's kill list {dict(got - pairs)} extra, {dict(pairs - got)} missing "
                                     f"(victim, killer) against the delivered deaths")


@invariant("scores_equal_facts")
def scores_equal_facts(world: World) -> None:
    """Each row's kills, deaths and hits equal the sum of the credited facts (a team kill is -1)."""
    sc, facts = _current(world)
    if sc is None:
        return
    kills, deaths, hits, _p = _expected(world, sc, facts)
    for r in sc.rows():
        pid = r["player_id"]
        want = (kills.get(pid, 0), deaths.get(pid, 0), hits.get(pid, 0))
        have = (r["kills"], r["deaths"], r["hits"])
        if want != have:
            _fail("scores_equal_facts", f"{r['display']}: board (kills, deaths, hits)={have}, facts say {want}")


@invariant("team_score_equals_facts")
def team_score_equals_facts(world: World) -> None:
    """A65 (F354): each team's score is its players' credited kills (a team kill is -1) plus its team-only kills, and
    a team-only kill adds to no player's row (`scores_equal_facts` checks the rows without them)."""
    sc, facts = _current(world)
    if sc is None or sc.mode == "ffa":
        return
    kills, _d, _h, _p = _expected(world, sc, facts)
    want: Counter = _team_credits(world, sc, facts)
    for pid, k in kills.items():
        want[world.team_of(pid)] += k
    have = sc.team_scores()
    if any(have.get(t, 0) != want.get(t, 0) for t in set(have) | set(want)):
        _fail("team_score_equals_facts", f"team scores {have}, the facts say {dict(want)} "
                                         f"(team-only kills {dict(_team_credits(world, sc, facts))})")


@invariant("no_kill_cue_after_end")
def no_kill_cue_after_end(world: World) -> None:
    """F357 (Tony 2026-09-25): MC sends no kill cue (and so no medal cue) for a kill it processes after the whistle,
    whatever ended the match. Every kill cue for this match left MC before the match finished, before the time
    limit ran out, before a frag cap froze the match (a same-batch cue after the cap leaves before the finish),
    and never in RECAP."""
    sc = match_scorer(world.session)
    if sc is None or world.match_id is None:
        return
    # F451: "after the finish" is an ORDER, read off a monotonic clock. MC's own stamps can step back (WSL2 TimeSync,
    # an NTP step), and then a cue sent before the finish carries a later `sent_ms` than the finish's `at_ms`.
    fin_rec = next((f for f in world.finishes if f["match_id"] == world.match_id), None)
    fin = fin_rec.get("at_ms") if fin_rec else None
    fin_mono = fin_rec.get("mono") if fin_rec else None
    buzzer = sc.go_live_t + sc.time_limit_s * 1000 if sc.time_limit_s else None
    for c in world.kill_cues:
        if c["match_id"] != world.match_id:
            continue
        late = [why for why, bad in (("in RECAP", c["phase"] == "recap"),
                                     ("after the finish", fin_mono is not None and c["mono"] > fin_mono),
                                     ("after the time limit", buzzer is not None and c["sent_ms"] > buzzer),
                                     # the cap as it stood WHEN the cue left: a moved-back end makes the final
                                     # `limit_reached_t` earlier than cues that were legitimate at the time
                                     ("after the frag cap froze the match", c.get("cap_t") is not None)) if bad]
        if late:
            _fail("no_kill_cue_after_end", f"a kill cue left MC {', '.join(late)}: {c} (finish {fin}, buzzer {buzzer})")


@invariant("after_whistle_kept_not_counted", when="end")
def after_whistle_kept_not_counted(world: World) -> None:
    """F357: a kill stamped after the end is kept and shown (the recap's `after_end`, by player) and counted in
    nothing (`kills_credited_once` and `scores_equal_facts` keep it off the board; this checks it is shown)."""
    s = world.session
    sc = match_scorer(s)
    if sc is None:
        return
    want: dict[str, dict[str, int]] = {}
    for f in taken_facts(world, sc):
        if f["status"] != "after_end" or f["kind"] != "death":
            continue
        want.setdefault(f["pid"], {"kills": 0, "deaths": 0})["deaths"] += 1
        if f["killer"] and not _friendly(world, f["killer"], f["pid"]):
            want.setdefault(f["killer"], {"kills": 0, "deaths": 0})["kills"] += 1
    have = (sc.after_end() or {}).get("by_player", {})
    if {k: dict(v) for k, v in have.items()} != want:
        _fail("after_whistle_kept_not_counted", f"after-whistle block {have}, the facts after the end say {want}")
    recap = s.last_recap or {}
    rows = {r["player_id"]: r for r in recap.get("rows") or []}
    for pid, v in want.items():
        r = rows.get(pid)
        if r is not None and (r.get("after_end_kills", 0), r.get("after_end_deaths", 0)) != (v["kills"], v["deaths"]):
            # the stored recap is taken at the finish; a fact after it re-runs `recap()`, so compare the live view
            live = next((x for x in sc.rows() if x["player_id"] == pid), {})
            if (live.get("after_end_kills", 0), live.get("after_end_deaths", 0)) != (v["kills"], v["deaths"]):
                _fail("after_whistle_kept_not_counted", f"{pid}'s row shows after-whistle {live}, the facts say {v}")


@invariant("no_fact_double_counted")
def no_fact_double_counted(world: World) -> None:
    """MC has taken each delivered fact of this match exactly once: its dedup set is exactly the
    delivered (node, seq) set, whatever was resent, reordered or replayed after a restart."""
    sc, facts = _current(world)
    if sc is None:
        return
    want = {(nid, seq) for nid, seq, _ev in facts}
    have = set(sc.seen)
    if want != have:
        _fail("no_fact_double_counted", f"MC took {sorted(have - want)[:5]} it was never sent; "
                                        f"lost {sorted(want - have)[:5]}")


@invariant("stale_match_parks")
def stale_match_parks(world: World) -> None:
    """A fact stamped with another match's id is parked by the MC that took it, and scores nothing.
    (Scoring nothing is also `no_fact_double_counted`: the dedup set holds this match's facts only.)"""
    sc = match_scorer(world.session)
    if sc is None or world.stack is None:
        return
    parked = {(nid, ev.get("seq")) for nid, ev, _t in sc.parked}
    pending = {(n.node_id, s) for n in world.nodes for s, _ in n.ring}
    for nid, seq, gen in world.stale_facts:
        if gen == world.stack.generation and (nid, seq) not in pending and (nid, seq) not in parked:
            _fail("stale_match_parks", f"the stale-match fact {nid}#{seq} was delivered and not parked")


@invariant("pools_in_range")
def pools_in_range(world: World) -> None:
    """No node and no MC mirror ever holds a negative pool or one above the armed maximum."""
    for n in world.nodes:
        if not (0 <= n.hp <= n.max_hp and 0 <= n.armor <= n.max_armor):
            _fail("pools_in_range", f"node {n.index}: hp {n.hp}/{n.max_hp}, armor {n.armor}/{n.max_armor}")
    sc = match_scorer(world.session)
    if sc is None:
        return
    top = max((max(n.max_hp, n.max_armor) for n in world.nodes), default=0)
    for pid, st in sc.stats.items():
        if st.hp < 0 or st.armor < 0 or st.hp > top or st.armor > top:
            _fail("pools_in_range", f"MC mirrors {pid}: hp {st.hp}, armor {st.armor} (max {top})")
        if st.deaths < 0 or st.hits < 0 or st.assists < 0:
            _fail("pools_in_range", f"MC holds a negative count for {pid}: {st.deaths}/{st.hits}/{st.assists}")


@invariant("one_death_per_life")
def one_death_per_life(world: World) -> None:
    """A player dies at most once per life: deaths never outrun respawns + 1."""
    sc, facts = _current(world)
    if sc is None:
        return
    respawns = Counter(ev.get("player_id") for _n, _s, ev in facts if ev.get("type") == "respawn")
    post_deaths = Counter(ev.get("player_id") for _n, ev, _t in sc.post_end if ev.get("type") == "death")
    for pid, st in sc.stats.items():
        if st.deaths + post_deaths.get(pid, 0) > respawns.get(pid, 0) + 1:
            _fail("one_death_per_life", f"{pid}: {st.deaths} deaths (+{post_deaths.get(pid, 0)} after the end) "
                                        f"with only {respawns.get(pid, 0)} respawns")


def _judged_t(world: World, nid: str, seq: int, ev: dict) -> int:
    """The time to judge a credited fact by: its own `t`, or, when MC scored it at arrival because the node's clock had
    stepped (the tap's `stepped` flag, F474), the `t_recv` it was scored at."""
    for entries in world.ingests.values():
        for e in entries:
            if e["node_id"] == nid and e["seq"] == seq and e["result"] == "scored" and e.get("stepped"):
                return int(e["t_recv"])
    return int(ev.get("t", 0))


@invariant("credited_inside_window")
def credited_inside_window(world: World) -> None:
    """A6.1: no credited fact from a clock-synced node carries a time after the match's end.

    The TIME LIMIT is known from the start, so no credited fact may be later than it, whenever it
    arrived. The operator's END and a FRAG CAP are moments MC learns as they happen: a fact MC took
    BEFORE that moment was scored by the rules in force then, so only a fact that arrived after it is
    judged by the end. (A fact from a phone whose clock runs ahead can carry a time after a cap that
    MC reached on an earlier arrival. Contracts §4 lets the end move EARLIER only, so that kill stays
    credited: un-crediting it would leave a match ended on a cap nobody holds.) The runner marks
    `end_delivered` after the step that ended the match, so a fact in that same step is exempt too:
    the chaos run cannot tell which of them arrived first."""
    sc, facts = _current(world)
    if sc is None:
        return
    tl = sc.time_limit_s
    limits = [sc.go_live_t + tl * 1000] if tl else []
    reason = next((f["reason"] for f in world.finishes if f["match_id"] == sc.match_id), None)
    host_end = reason in ("host", "time", "frag_limit") and sc.end_t is not None
    post = _post_end_keys(sc)
    before_end = world.end_delivered or set()
    for nid, seq, ev in facts:
        # a tally (a phone's possession, or a hill's own relayed by a phone, A88) speaks for the whole game and arrives
        # after the whistle by design: its own `t` is when it was sent, not a moment of play
        if (nid, seq) in post or ev.get("type") in ("possession", "hill_tally") or not world.session.synced_at_lobby.get(nid):
            continue
        t = _judged_t(world, nid, seq, ev)
        end = min(limits) if limits else None
        if host_end and sc.end_t is not None and (nid, seq) not in before_end:
            end = sc.end_t if end is None else min(end, sc.end_t)
        if end is not None and t > end:
            _fail("credited_inside_window",
                  f"{nid}#{seq} {ev.get('type')} at t={t} is credited, but the match ended at {end} "
                  f"({(t - end) / 1000:.1f} s earlier; end by {reason})")


@invariant("legal_phase_transitions")
def legal_phase_transitions(world: World) -> None:
    """The phase machine only moves along legal edges, and a restart resumes the phase it left.

    A restart before the match is the exception: restore keeps the durable work (roster, config, teams,
    stations) but not the phase, the LOAD or the lobby push, so a pre-match restart always comes back
    in MUSTER (contracts A46 (2); `mc/API.md` "Restore brings back ONLY the durable work")."""
    for a, b, how in world.transitions:
        if how == "resume":
            if a in PRE_MATCH:
                if b != "muster":
                    _fail("legal_phase_transitions",
                          f"an MC restart in {a.upper()} came back in {b.upper()}, not MUSTER (A46)")
            elif b != a and not (a in ("live", "armed") and b == "recap"):
                _fail("legal_phase_transitions", f"an MC restart in {a.upper()} came back in {b.upper()}")
        elif (a, b) not in LEGAL:
            _fail("legal_phase_transitions", f"illegal phase change {a.upper()} -> {b.upper()}")


@invariant("tick_never_raises")
def tick_never_raises(world: World) -> None:
    """`Session.tick()` never raises. The server logs a failed tick and carries on, so a raise there is
    silent in the field: the timed end, the countdown and the end re-delivery would all stop."""
    if world.tick_errors:
        _fail("tick_never_raises", f"{len(world.tick_errors)} tick(s) raised; first: {world.tick_errors[0]}")


@invariant("no_config_to_live_node")
def no_config_to_live_node(world: World) -> None:
    """MC never pushes a `config` to a node in the middle of its match (a re-push clears `spawned`)."""
    for n in world.nodes:
        if n.live_configs:
            _fail("no_config_to_live_node", f"node {n.index} took {n.live_configs} config push(es) while LIVE")


@invariant("game_byte_matches_stations")
def game_byte_matches_stations(world: World) -> None:
    """One game byte per match (the 0.4.10 hotfix): a connected node that holds MC's current head holds the
    byte MC arms its stations with (`_arm_station` sends `_game_byte()` as `station_config.game`), across
    restarts and crashes. A phone on another byte ignores every MC-armed station, and they ignore it."""
    s = world.session
    want = s._game_byte()
    for n in world.nodes:
        cfg = n.context.get("config")
        if not n.link_up or not isinstance(cfg, dict) or cfg.get("config_id") != s.config.get("config_id"):
            continue
        if cfg.get("game_byte") != want:
            _fail("game_byte_matches_stations",
                  f"node {n.index} holds game_byte {cfg.get('game_byte')!r}; MC arms stations with {want}")


def _phone_timed(world: World) -> bool:
    """Domination scored from the phones' owner timelines (Tony 2026-11-07): an owned hill scores while MC is down, so
    the points grow across a restart, and the target can be crossed on the new MC's clock."""
    cfg = getattr(world.session, "config", None) or {}
    return cfg.get("mode") in OWNERSHIP_SCORED_MODES and bool(getattr(match_scorer(world.session), "own_changes", None))


def _target_ended_in_restart(world: World, c: dict) -> bool:
    return (_phone_timed(world) and c.get("phase_before") == "live" and c["after"].get("phase") == "recap"
            and world.session.end_reason == "hold_target")


@invariant("snapshot_survives_restart")
def snapshot_survives_restart(world: World) -> None:
    """An MC restart mid-match brings back the same match, phase and board (a phone-timed Domination match may come back
    ended: its target was crossed on the clock while MC restarted)."""
    for c in world.restart_checks:
        b, a = c["before"], c["after"]
        if _target_ended_in_restart(world, c) and (b["match_id"], b["rows"]) == (a["match_id"], a["rows"]):
            continue
        # A46 (2): a pre-match restart boots in MUSTER by design; the match id and the board must still hold.
        want_phase = "muster" if b["phase"] in PRE_MATCH else b["phase"]
        if (b["match_id"], want_phase, b["rows"]) != (a["match_id"], a["phase"], a["rows"]):
            diff = {pid: (b["rows"].get(pid), a["rows"].get(pid)) for pid in set(b["rows"]) | set(a["rows"])
                    if b["rows"].get(pid) != a["rows"].get(pid)}
            _fail("snapshot_survives_restart",
                  f"restart at step {c['step']}: {b['phase']}/{b['match_id']} -> {a['phase']}/{a['match_id']}; "
                  f"rows changed {diff}")


@invariant("kills_credited_after_resume", when="end")
def kills_credited_after_resume(world: World) -> None:
    """The recap credits delivered death facts after a restart, even if resumed phones fail to bind."""
    s = world.session
    sc = match_scorer(s)
    if sc is None or s.last_recap is None or not world.restart_checks:
        return
    if not any(c["before"]["match_id"] == sc.match_id for c in world.restart_checks):
        return
    num_pid = world.num_to_pid()
    expected: Counter = Counter()
    inputs = {(e["node_id"], e["seq"]): e for e in getattr(world, "ingests", {}).get(id(sc), [])}
    for nid, seq, ev in world.ledger.delivered(world.nodes, sc.match_id):
        if ev.get("type") != "death":
            continue
        seen = inputs.get((nid, seq))
        # Use the boundary the fact met on arrival. A later frag cap can move the final end
        # earlier than a kill that MC already credited before the whistle.
        boundary = seen.get("end_t") if seen else sc.end_t
        effective_t = _eff_t(seen, ev) if seen else int(ev.get("t", 0))
        if boundary is not None and effective_t > boundary:
            continue
        victim = str(ev.get("player_id"))
        killer = num_pid.get(int(ev.get("shooter_num", 0) or 0))
        if killer is None or killer == victim:
            continue
        friendly = sc.mode != "ffa" and world.team_of(killer) == world.team_of(victim)
        if friendly and seen and seen.get("cap_recv") is not None and seen["t_recv"] > seen["cap_recv"]:
            continue
        expected[killer] += -1 if friendly else 1
    rows = {r["player_id"]: r for r in s.last_recap.get("rows") or []}
    for pid in set(expected) | set(rows):
        actual = rows.get(pid, {}).get("kills", 0)
        if actual != expected[pid]:
            _fail("kills_credited_after_resume",
                  f"{pid} has {actual} recap kills after a restart; the delivered ledger says {expected[pid]}")


@invariant("hold_target_survives")
def hold_target_survives(world: World) -> None:
    """The next match uses the hold target the operator last set, including an explicit clear."""
    if not getattr(world, "hold_target_recorded", False):
        return
    expected = world.expected_hold_target_s
    actual = (world.session.config.get("scoring") or {}).get("hold_target_s")
    if actual != expected:
        _fail("hold_target_survives", f"the operator set {expected!r}; the config holds {actual!r}")
    sc = match_scorer(world.session)
    if sc is not None and world.session.phase in ("armed", "live") and sc.hold_target_s != expected:
        _fail("hold_target_survives", f"the operator set {expected!r}; the match uses {sc.hold_target_s!r}")


@invariant("mode_params_survives")
def mode_params_survives(world: World) -> None:
    """A PLAY pick uses the gameplay parameters the operator selected."""
    expected = getattr(world, "expected_mode_params", None)
    if expected is None:
        return
    actual = world.session.config.get("mode_params") or {}
    if actual != expected:
        _fail("mode_params_survives", f"the operator selected {expected!r}; the config holds {actual!r}")


def _retired_scorer(world: World):
    """The scorer of the match the operator rolled past, once a late fact was flushed into it."""
    mid = getattr(world, "retired_flushed", None)
    if mid is None:
        return None, None
    retired = world.session.retired
    sc = retired.scorer if retired is not None else None
    if sc is None or sc.match_id != mid:
        sc = next((x for x in reversed(_scorers_of(world, mid)) if x is not match_scorer(world.session)), None)
    return mid, sc


@invariant("retired_recap_matches_ledger")
def retired_recap_matches_ledger(world: World) -> None:
    """F471 (review 2026-10-05): after a late fact reaches a match the operator already rolled past, that match's
    scorer, its recap and its archived recap all equal what the Ledger delivered for it (no lost or mis-scored
    late death). Registered before `archive_row_matches_match_config`, so it is judged even while F471 is open."""
    mid, sc = _retired_scorer(world)
    if mid is None:
        return
    if sc is None or sc.match_id != mid:
        _fail("retired_recap_matches_ledger", f"MC kept no scorer for retired match {mid}")
    facts = [f for f in world.ledger.delivered(world.nodes, mid) if f[2].get("type") not in UNSCORED]
    kills, deaths, _h, pairs = _expected(world, sc, facts)
    got = Counter((k["victim"], k["killer"]) for k in sc.kills)
    if got != pairs:
        _fail("retired_recap_matches_ledger", f"{mid}: kill list {dict(got - pairs)} extra, {dict(pairs - got)} "
                                              "missing against the delivered deaths")
    want = {p["player_id"]: (kills.get(p["player_id"], 0), deaths.get(p["player_id"], 0)) for p in world.players}
    recaps = {"the retired recap": (world.session._ended.get(mid) or {}).get("recap")}
    if world.session.store is not None:
        row = next((r for r in world.session.store.matches() if r["match_id"] == mid), None)
        recaps["the archive recap"] = row["recap"] if row else None
    for where, recap in recaps.items():
        if recap is None:
            _fail("retired_recap_matches_ledger", f"{mid}: {where} is missing after the late flush")
        rows = {r["player_id"]: (r.get("kills", 0), r.get("deaths", 0)) for r in recap.get("rows") or []}
        bad = {pid: (rows.get(pid, (0, 0)), w) for pid, w in want.items() if rows.get(pid, (0, 0)) != w}
        if bad:
            _fail("retired_recap_matches_ledger", f"{mid}: {where} (kills, deaths) differ from the Ledger: "
                                                  f"{{pid: (recap, ledger)}} {bad}")


@invariant("archive_row_matches_match_config")
def archive_row_matches_match_config(world: World) -> None:
    """Each archived match keeps its own start config, including after a retired match takes a late fact.
    Once a late fact reached a retired match, that match's row and recap MUST exist (never a vacuous pass)."""
    starts = {r["match_id"]: r for r in getattr(world, "match_starts", [])}
    if not starts or world.session.store is None:
        return
    rows = {row["match_id"]: row for row in world.session.store.matches()}
    retired = getattr(world, "retired_flushed", None)
    if retired is not None and (retired not in rows or not rows[retired].get("recap")):
        _fail("archive_row_matches_match_config",
              f"retired match {retired} took a late fact, but the archive holds no row with a recap for it")
    for match_id, row in rows.items():
        if match_id not in starts:
            continue
        started = starts[match_id]
        config = row["config"]
        if config.get("mode") != started["mode"]:
            _fail("archive_row_matches_match_config",
                  f"{match_id} started in {started['mode']!r}; its archive says {config.get('mode')!r}")
        for key, expected in started["config"].items():
            if json.dumps(config.get(key), sort_keys=True) != json.dumps(expected, sort_keys=True):
                _fail("archive_row_matches_match_config",
                      f"{match_id} started with {key}={expected!r}; its archive says {config.get(key)!r}")


@invariant("station_ids_unique")
def station_ids_unique(world: World) -> None:
    """Two assigned utility stations never carry the same numeric station id."""
    ids = [row["id"] for row in world.session._station_ids()]
    if len(ids) != len(set(ids)):
        _fail("station_ids_unique", f"assigned station ids repeat: {ids}")


@invariant("station_restore_keeps_free_id")
def station_restore_keeps_free_id(world: World) -> None:
    """RESTORE returns the old station id when no other station took it."""
    for row in getattr(world, "station_restores", []):
        if row["old_id_was_free"] and row["restored_id"] is not None and row["restored_id"] != row["old_id"]:
            _fail("station_restore_keeps_free_id",
                  f"RESTORE gave id {row['restored_id']}; old free id was {row['old_id']}")


@invariant("pickup_credited")
def pickup_credited(world: World) -> None:
    """A56 + F454: a take the world KNOWS is real (sent after the item appeared on MC's clock) is credited to the
    player who took it, by the precedence rule: a phone's pickup credits its player, the station's own report is
    final and corrects a conflicting phone claim, and a later phone fact never overrides it. The feed shows one
    TOOK line for that take, naming that player. Judged once, in the step that made the take."""
    rows = world.session.powerup_ledger.rows
    for want in getattr(world, "pickup_expectations", []):
        if want["judged"]:
            continue
        want["judged"] = True
        row = rows.get(want["nid"])
        if row is None:
            _fail("pickup_credited", f"station {want['nid']} has no item schedule for the take at step {want['step']}")
        got = (row.get("available"), row.get("taken_by"), bool(row.get("by_station")))
        if got != (False, want["num"], want["by_station"]):
            _fail("pickup_credited", f"station #{want['station_id']}: a real take by player {want['num']} "
                                     f"(by station: {want['by_station']}) left (available, taken_by, by_station)={got}")
        took = [e for e in world.session.feed if e.get("id") not in want["feed_before"] and e.get("tag") == "POWERUP"
                and " TOOK " in e.get("text", "") and e["text"].endswith(f"STATION #{want['station_id']}")]
        if len(took) != 1 or not took[0]["text"].startswith(f"{want['display']} TOOK "):
            _fail("pickup_credited", f"station #{want['station_id']}: the feed should hold one TOOK line naming "
                                     f"{want['display']}, it holds {[e['text'] for e in took]}")


# T2 (maintainability review 2026-10-10): the `/api/state` keys a CLEAN restart may change, each with its reason. Every
# other key must come back as it was. MC lost restart state one field at a time before this guard (the KOTH hold
# target and mode_params, node bindings); the phone's losses (powerup seen map, stun, poison) never reach /api/state
# and are guarded by the app's own tests. A key that is new state belongs in the snapshot, not on this list.
RESTART_VOLATILE: dict[str, str] = {
    r"t|readiness\.t": "the clock reading of the snapshot itself",
    r"session_id": "each MC process is a new session",
    r"notices|notices\.new_phone": "F659: NEW PHONE JOINED is a 10-minute operator line that a restart clears by design; the bare `notices` leaf is the dict left empty by it (anchored, so every other notice stays checked)",
    r"restored_from\..*": "says this process was restored, which is the point",
    r"feed|feed\[.*":"the resume adds its own RESUMED line (checked separately: every old line stays, in order)",
    r"nodes|nodes\[.*": "live links: the nodes reconnect to the new MC on their own backoff",
    r"start\.per_node.*": "each node's live arm state, re-sent on its hello",
    r"sync\.rows\[.*\]\.(ack_state|bound|gun_acked|gun_echo|gun_sent|phone_game)|sync\.totals\..*|sync\.unconfigured":
        "each row's ack and echo come from its bound node (the rows' bundles stay checked); `phone_game` is true once"
        " that ack is in (told >= acked, bench 2026-11-01), so it follows `gun_acked`",
    r"versions\.(field|newest).*|coverage\.(bound|on_backhaul|on_cellular)|kit\.kitted|mc_confidence\..*":
        "derived from the bound nodes (A28.4: `on_backhaul` and `on_cellular` count each bound node's link path)",
    r"readiness\..*|lobby\.all_acked": "derived from the bound nodes (none are bound yet straight after a resume)",
    r"players\[.*\]\.node_id": "the binding returns on the node's hello",
    r"live\.rows\[.*\]\.(sync_age_ms|status|respawn_in_s|gun_locked)": "derived from the node's last status"
        " (`gun_locked` is restated on every heartbeat, F694)",
    r"lobby\.pushed": "a resume never re-pushes: a re-hello carries no config (`resume_match`)",
    r"game\.sent": "deliveries this process made (2026-09-16): the LOAD survives a restart, who was told is told again",
    r"recap\.parked": "other matches' facts; the resume imports only this match's",
    r"station_departures\[.*\]\.(line|returned)": "`returned` is set again on the station's next hello (`to_snapshot`"
        " drops it) and the line reads it and the station's link",
    r"lan\.auth_required": "this process's own --no-auth setting, not match state",
    # only a station's LINK fields; its assignment, item schedule, game and lock stay checked (unassigned rows are
    # dropped before comparing: they exist only while that phone is linked)
    r"stations\[[^\]]*\]\.(app_ver|arm_pending|armed|armed\..*|attention|last_seen_ms|online|report|report\..*)"
    r"|recap\.stations\[.*\]\.heard": "station links: S5(a) keeps the assignment and re-arms on its hello",
    r"stations\[[^\]]*\]\.range_edits\[.*\]\.age_ms": "an age: `now` minus the saved edit time",
}
# KNOWN, not volatile: the live path judges first blood, streaks and their medals in ARRIVAL order and a replay judges
# them in `t` order (`Session._match_facts`, A63), so a restart can move them. That is mc.md #3 (the match record),
# which this guard is the safety net for: delete these rows when #3 makes the two orders agree.
RESTART_KNOWN: dict[str, str] = {
    r"(live|recap)\.rows\[.*\]\.(first_blood|streak|best_streak|multi_best|medals)": "mc.md #3: arrival vs t order",
    r"recap\.honors\[.*": "mc.md #3: honours read first blood and streaks",
}
_VOLATILE_RE = re.compile("^(?:" + "|".join(f"(?:{k})" for k in {**RESTART_VOLATILE, **RESTART_KNOWN}) + ")$")


_POSSESSION_RE = re.compile(r"^(live|recap)\.possession\.(by_team\..*|neutral_s)$")
_WINNER_RE = re.compile(r"^(live|recap)\.winner(\..*)?$")   # a provisional winner follows the growing points


FEED_SHOWN = 50   # `Session._snapshot_feed` shows the newest 50 lines


# The config warnings that read the KOTH hill station's link (its online state), not the saved config.
_HILL_LINK_WARNINGS = ("SETUP: THE CONTROL POINT IS A BLUETOOTH STATION", "SETUP: THE HILL IS OFFLINE")
# A10's "N LOADOUTS RESET BY ..." notice lives until the next config PUT and is not saved (`Session._policy_notice`).
_UNSAVED_WARNING = re.compile(r"^\d+ LOADOUTS? RESET BY ")


def _comparable(state: dict) -> dict:
    """Drop what exists only while a node is linked: an unassigned station row, and the hill-link config warnings."""
    return {**state, "stations": [r for r in state.get("stations") or [] if r.get("assigned")],
            "config_warnings": [w for w in state.get("config_warnings") or [] if not str(w).startswith(_HILL_LINK_WARNINGS) and not _UNSAVED_WARNING.match(str(w))]}


def _flat(o, path: str = "") -> dict:
    """Flatten JSON to dotted paths; a list of rows is keyed by its id, so a re-sort is not a change."""
    if isinstance(o, dict):
        out: dict = {}
        for k, v in o.items():
            out.update(_flat(v, f"{path}.{k}" if path else str(k)))
        return out or {path: {}}
    if isinstance(o, list) and o and all(isinstance(x, dict) for x in o):
        out, used = {}, set()
        for i, x in enumerate(o):
            key = x.get("player_id") or x.get("node_id") or x.get("gun_id") or x.get("key") or i
            key = f"{key}#{i}" if key in used else key     # two rows on one id (honours) must not hide each other
            used.add(key)
            out.update(_flat(x, f"{path}[{key}]"))
        return out
    return {path: o}


@invariant("state_survives_restart")
def state_survives_restart(world: World) -> None:
    """An MC restart keeps MC's own state.

    A CLEAN restart in ARMED or LIVE brings back every `/api/state` key that is not on RESTART_VOLATILE or RESTART_KNOWN.
    A crash (which may lose the last debounced snapshot write) and a pre-match restart (which boots in MUSTER) still
    keep the whole saved `config`. A node bound before the restart is bound to the same player again once it is back.
    Phone-side state (the powerup seen map, stun, poison) never reaches `/api/state`: the app's own tests guard it."""
    for c in world.restart_checks:
        if "state_before" not in c:
            continue
        ended = _target_ended_in_restart(world, c)   # the match ended in the restart: only config and bindings must hold
        b, a = _comparable(c["state_before"]), _comparable(c["state_after"])
        fb, fa = _flat(b), _flat(a)
        if _phone_timed(world):
            # an owned hill scored while MC restarted: its points may grow, never shrink
            grew = [k for k in set(fb) & set(fa) if _POSSESSION_RE.match(k) and isinstance(fb[k], int)
                    and isinstance(fa[k], int) and fa[k] >= fb[k]]
            for k in grew:
                fa[k] = fb[k]
            for k in [k for k in set(fb) | set(fa) if _WINNER_RE.match(k)]:   # the final winner: `domination_hills_check`
                fb.pop(k, None)
                fa.pop(k, None)
        gone = object()                  # a key that vanished differs from one that holds None
        in_play = c.get("phase_before") in ("armed", "live")
        full = in_play and not c.get("crash") and not ended
        # The config is frozen in play, so even a crash keeps it; a pre-match crash may lose an edit made in the last
        # debounce window (2 s), so only a CLEAN pre-match restart is held to it.
        config_only = not full and (in_play or not c.get("crash"))
        lost = sorted(k for k in set(fb) | set(fa) if fb.get(k, gone) != fa.get(k, gone)
                      and (not _VOLATILE_RE.match(k) if full
                           else config_only and k.startswith("config.") and k != "config.config_id"))
        if full:
            lost += _feed_lost(b, a)
        lost += _bindings_lost(world, c)
        if lost:
            _fail("state_survives_restart", f"restart at step {c['step']} ({c['phase_before']}"
                  f"{', crash' if c.get('crash') else ''}) changed "
                  + "; ".join(f"{k}: {str(fb.get(k))[:60]!r} -> {str(fa.get(k))[:60]!r}" for k in lost[:8]))


def _feed_lost(b: dict, a: dict) -> list[str]:
    """The feed is newest first and the resume adds its RESUMED line: the old lines must still be there, in order,
    from the newest. At the FEED_SHOWN cap only the oldest lines the new ones pushed past it may go."""
    old_feed, new_feed = b.get("feed") or [], a.get("feed") or []
    rest, kept = iter(new_feed), 0
    for line in old_feed:
        if not any(line == x for x in rest):
            break
        kept += 1
    added = sum(1 for x in new_feed if x not in old_feed)
    may_drop = max(0, len(old_feed) + added - FEED_SHOWN)     # exactly the oldest lines the cap pushed out
    return ["feed (an old line is missing or out of order)"] if kept < len(old_feed) - may_drop else []


def _bindings_lost(world: World, c: dict) -> list[str]:
    """Opus r1: a lost binding cannot show straight after the resume (no node has said hello yet). Read it later: a
    node that was bound before the restart and is linked and synced to THIS MC now must be bound to the same player."""
    if world.session.phase not in ("armed", "live"):
        return []
    now = {p["player_id"]: p.get("node_id") for p in world.session.snapshot().get("players") or []}
    seen = {nid for nid, n in (world.session.nodes or {}).items() if not n.get("stale")}   # MC has had its hello
    back = {n.node_id for n in world.nodes if n.link_up} & seen
    # Only an UNBOUND player is a loss: a hot swap may legitimately re-bind them to another node.
    return [f"players[{p['player_id']}].node_id (node {p['node_id']} is back and the player is unbound)"
            for p in c["state_before"].get("players") or []
            if p.get("node_id") in back and p["player_id"] in now and now[p["player_id"]] is None
            and not any(r.get("step", 0) > c["step"] for r in world.restart_checks)]


@invariant("possession_is_max_merged")
def possession_is_max_merged(world: World) -> None:
    """KOTH: each team's possession is the highest cumulative report any node delivered, never a sum,
    and never more than the match length."""
    sc, facts = _current(world)
    if sc is None:
        return
    best: dict[int, int] = {}
    for _nid, _seq, ev in facts:
        if ev.get("type") != "possession":
            continue
        for tid, ms in (ev.get("hold_ms") or {}).items():
            best[int(tid)] = max(best.get(int(tid), 0), int(ms))
    if not best:
        return
    cap = (sc.time_limit_s or 0) * 1000 or None
    poss = sc.possession() or {}
    tid_team = {t["tid"]: team_id for team_id, t in sc.teams.items()}
    want: dict[str, int] = {team_id: 0 for team_id in sc.teams}
    neutral = 0
    for tid, ms in best.items():
        ms = min(ms, cap) if cap else ms
        if tid in tid_team:
            want[tid_team[tid]] += ms
        else:
            neutral += ms
    want_s = {k: round(v / 1000) for k, v in want.items()}
    if poss.get("by_team") != want_s or poss.get("neutral_s") != round(neutral / 1000):
        _fail("possession_is_max_merged", f"MC possession {poss.get('by_team')} neutral {poss.get('neutral_s')}, "
                                          f"the reports say {want_s} neutral {round(neutral / 1000)}")


def credited_enemy_kills(world: World, sc, *, cued_before_end: bool = False) -> Counter:
    """The kills the ledger says MC must credit and cue: (killer, victim, t) for every emitted death of
    this match that is not parked after the end, whose shooter is a rostered player other than the
    victim, and that is not a team kill. Read from EVERY emitted fact, not only the acknowledged ones:
    MC can cue a kill before its ack reaches the node, and the cue must still match a real fact.

    `cued_before_end`: also count a death parked after the end if MC held it BEFORE the whistle
    (`world.end_delivered`). A late fact can move a frag-cap end EARLIER (A24/M2), and that parks a kill
    MC had already credited and cued live. A cue cannot be taken back, so that cue is legitimate."""
    num_pid = world.num_to_pid()
    post = _post_end_keys(sc)
    held = (world.end_delivered or set()) if cued_before_end else set()
    out: Counter = Counter()
    for (nid, seq), ev in world.ledger.facts.items():
        if ev.get("type") != "death" or ev.get("match_id") != sc.match_id:
            continue
        if (nid, seq) in post and (nid, seq) not in held:
            continue
        victim = str(ev.get("player_id"))
        killer = num_pid.get(int(ev.get("shooter_num", 0) or 0))
        if killer is None or killer == victim:
            continue
        if world.scenario.mode != "ffa" and world.team_of(killer) == world.team_of(victim):
            continue
        out[(killer, victim, _scored_t(world, nid, seq, ev))] += 1
    return out


def _scored_t(world: World, nid: str, seq: int, ev: dict) -> int:
    """The time MC scored this fact at: the fact's own `t`, except a fact MC took from a node whose clock stepped
    after its sync (F474), which MC scores at arrival. The tap records MC's verdict on the node's clock at the call."""
    t = int(ev.get("t", 0))
    for entries in world.ingests.values():
        for e in entries:
            if e["node_id"] == nid and e["seq"] == seq and e["result"] == "scored":
                return int(e["t_recv"]) if e.get("stepped") else t
    return t


def kill_feedback(world: World) -> Counter:
    """Every `feedback` of kind "kill" each node received, keyed as `credited_enemy_kills` keys them.
    A cue addressed to a player other than the node's own is keyed to the node's player, so a misroute
    shows up as a cue for a kill that player never made."""
    got: Counter = Counter()
    for n in world.nodes:
        own = world.players[n.index]["player_id"]
        for fb in n.feedback:
            if fb.get("kind") != "kill":
                continue
            who = fb.get("player_id") if fb.get("player_id") == own else f"{own}<-misrouted:{fb.get('player_id')}"
            got[(who, fb.get("victim"), int(fb.get("t", 0) or 0))] += 1
    return got


@invariant("kill_feedback_matches_credit")
def kill_feedback_matches_credit(world: World) -> None:
    """brx1 + brx4 (2026-09-24): every kill cue MC sends to a node matches exactly one kill credited to
    that node's player. No cue for a death nobody is credited with (an unknown or unrostered shooter, a
    self-kill, a team kill), and never two cues for one kill (a duplicate, a resend, a restart, a resume).

    ONE-WAY on purpose: cues are a SUBSET of credited kills. MC skips a cue by design when the kill is
    older than FEEDBACK_MAX_AGE_MS on arrival (a flush after a drop, a clock jump), when the victim's node
    never synced its clock (A5.7), in a replay (`_replay`, `_retire_scorer`), and when the killer's node
    has no socket (best effort, no queue). A kill MC cued live and a late fact then parked, by moving a
    frag-cap end earlier, still counts as credited (see `credited_enemy_kills`). A scenario with none of those checks the other direction
    itself (`every_kill_cued` in scenarios/regressions.py)."""
    sc = match_scorer(world.session)
    if sc is None:
        return
    want = credited_enemy_kills(world, sc, cued_before_end=True)
    got = kill_feedback(world)
    extra = got - want
    if extra:
        _fail("kill_feedback_matches_credit",
              f"kill cues with no credited kill behind them (or one too many), as (player, victim, t): "
              f"{dict(list(extra.items())[:5])}")


# The medal table, read from `types.MEDALS` (the one table) and nowhere else.
_MULTI_COUNTS = sorted((m["count"], m["key"]) for m in MEDALS if m["kind"] == "multi")
_STREAK_COUNTS = {m["count"]: m["key"] for m in MEDALS if m["kind"] == "streak"}
_FIRST_KEY = next(m["key"] for m in MEDALS if m["kind"] == "first")
_KILLJOY_AT = next(m["count"] for m in MEDALS if m["kind"] == "killjoy")


def multi_medal_for(chain: int) -> str | None:
    """Halo 3's ladder: the HIGHEST multi medal whose count the chain has reached (None below the lowest)."""
    best = None
    for count, key in _MULTI_COUNTS:
        if chain >= count:
            best = key
    return best


def expected_medals(world: World, entries: list[dict]) -> list[tuple[str, str, int, tuple[str, ...]]]:
    """The medals each credited enemy kill must carry: (killer, victim, t, medals). See `medal_stream`."""
    return [(k, v, t, m) for k, v, t, m, _multi in medal_stream(world, entries)]


def medal_stream(world: World, entries: list[dict]) -> list[tuple[str, str, int, tuple[str, ...], int]]:
    """The medals each credited enemy kill must carry, derived from ONE scorer's input stream (the
    World's tap), as (killer, victim, t, medals) in the order the scorer took them.

    The fact's content comes from the ledger when it holds the (node, seq); the ORDER, t_recv, the batch
    re-base and the node's sync state come from the tap, because the medals depend on the order MC took
    the facts in, and a drop, a flush, a reorder or a restart's replay changes that order. MC's verdict
    ("scored" or not) is taken as given: dedup, the stale-match park and the end freeze are the other
    invariants' business. The rules, from scoring.py and types.MEDALS:

    * the chain: an enemy kill -CLOCK_TIE_MS to MULTI_KILL_MS after the killer's newest enemy kill so far (by the scored
      time) extends it; a bigger gap starts a new chain of 1. A LATE kill (a flush or a reorder whose t is
      more than CLOCK_TIE_MS before the newest kill; inside that band a swapped pair still chains) is a chain of 1 on its own: it never joins the running chain and never moves
      the newest-kill time back, and the running chain goes on (integration review 1, 2026-09-25). The
      killer's own death does NOT reset the chain (only the streak).
    * A5.7 suppression (the VICTIM's node never synced, or its batch was re-based): the kill scores
      multi 1 and leaves the chain as it was, but it still moves the killer's newest-kill time forward.
    * first blood: the first credited enemy kill this scorer took.
    * a streak medal at its exact count of enemy kills without a death or a (non-operator) respawn.
    * killjoy (A63): the VICTIM's streak, before this death resets it, is at least the killjoy count.
    """
    num_pid = world.num_to_pid()
    streak: Counter = Counter()
    last_t: dict[str, int] = {}
    chain: dict[str, int] = {}
    first_taken = False
    out = []
    for e in entries:
        if e["result"] != "scored" or not isinstance(e["ev"], dict):
            continue
        ev = world.ledger.facts.get((e["node_id"], e["seq"]), e["ev"]) if e["seq"] is not None else e["ev"]
        kind = ev.get("type")
        pid = str(ev.get("player_id"))
        if kind == "respawn":
            if not ev.get("operator"):
                streak[pid] = 0
            continue
        if kind != "death":
            continue
        if e["rebase"] is not None:
            t = int(ev.get("t", e["t_recv"])) + e["rebase"]
        elif e["synced"] and not e.get("stepped"):
            t = int(ev.get("t", e["t_recv"]))
        else:
            t = int(e["t_recv"])
        suppressed = e["suppress"] or not e["synced"]
        victim_streak = streak[pid]
        streak[pid] = 0
        killer = num_pid.get(int(ev.get("shooter_num", 0) or 0))
        if killer is None or killer == pid:
            continue
        if world.scenario.mode != "ffa" and world.team_of(killer) == world.team_of(pid):
            continue
        streak[killer] += 1
        multi = 1
        if not suppressed:
            gap = t - last_t[killer] if killer in last_t else None
            if gap is not None and gap < -CLOCK_TIE_MS:
                pass                        # a late kill: a chain of 1, the running chain untouched
            elif gap is not None and gap <= MULTI_KILL_MS:   # inside the clock band a swapped pair still chains
                chain[killer] = chain.get(killer, 1) + 1
                multi = chain[killer]
            else:
                chain[killer] = 1
        medals = []
        if not first_taken:
            first_taken = True
            medals.append(_FIRST_KEY)
        if (m := multi_medal_for(multi)) is not None:
            medals.append(m)
        if ev.get("melee") is True:            # A62: the melee medal, from the death fact's own flag
            medals.append("melee_kill")
        if victim_streak >= _KILLJOY_AT:
            medals.append("killjoy")
        if (m := _STREAK_COUNTS.get(streak[killer])) is not None:
            medals.append(m)
        last_t[killer] = max(last_t.get(killer, t), t)
        out.append((killer, pid, t, tuple(medals), multi))
    return out


@invariant("medals_track_credited_kills")
def medals_track_credited_kills(world: World) -> None:
    """Tony 2026-09-24 (Halo 3's multi-kill ladder): every enemy kill carries the medals its killer's
    credited kills imply: the ladder medal for the chain length at that kill, first blood once per match
    on the first credited kill, and a streak medal at its exact count (`expected_medals` has the rules).

    Two checks. (1) The current scorer's per-kill record (`kills[i]["medals"]`) equals what its own input
    stream implies, kill for kill. (2) Every kill cue a node received carries the medals that the input
    stream of SOME scorer of this match implies for that (killer, victim, t): the cue came from the scorer
    live at the time, which a restart or a frag-cap reconcile may since have replaced, and a replay can
    take the facts in another order. Check (2) is one-way, as `kill_feedback_matches_credit` is: MC skips a
    cue by design (a stale kill, an unsynced victim node, a replay, no socket), and that invariant already
    fails a cue with no credited kill behind it."""
    sc = match_scorer(world.session)
    if sc is None:
        return
    mine = world.ingests.get(id(sc), [])
    want = expected_medals(world, mine)
    have = [(k["killer"], k["victim"], int(k["t"]), tuple(k["medals"])) for k in sc.kills if "medals" in k]
    if want != have:
        i = next((j for j, (a, b) in enumerate(zip(want, have)) if a != b), min(len(want), len(have)))
        _fail("medals_track_credited_kills",
              f"kill #{i + 1} of {len(have)} (killer, victim, t, medals): MC recorded "
              f"{have[i] if i < len(have) else None}, its credited kills imply {want[i] if i < len(want) else None}")
    allowed: dict[tuple[str, str, int], set[tuple[str, ...]]] = {}
    for sid, entries in world.ingests.items():
        if getattr(world.scorers.get(sid), "match_id", None) != sc.match_id:
            continue
        for killer, victim, t, medals in expected_medals(world, entries):
            allowed.setdefault((killer, victim, t), set()).add(medals)
    for n in world.nodes:
        for fb in n.feedback:
            if fb.get("kind") != "kill" or fb.get("player_id") is None:
                continue
            key = (str(fb["player_id"]), str(fb.get("victim")), int(fb.get("t", 0) or 0))
            if key not in allowed:
                continue            # a cue with no credited kill is `kill_feedback_matches_credit`'s to fail
            got = tuple(fb.get("medals") or ())
            if got not in allowed[key]:
                _fail("medals_track_credited_kills",
                      f"node {n.index}'s kill cue for {key} carried medals {list(got)}; the credited kills "
                      f"imply {sorted(allowed[key])}")


@invariant("frozen_team_kill_keeps_victim_death")
def frozen_team_kill_keeps_victim_death(world: World) -> None:
    """Integration review 2 (2026-09-25): a team kill that reaches MC after the frag-cap whistle (F356) is
    still the VICTIM's death. Only the killer's -1 is frozen. The oracle reads the scorer's input stream and
    the ledger, never MC's `post_end` list: every scored or frozen death is a death on the board, resets the
    victim's streak, and leaves a death mark in the victim's lives (SURVIVOR and IRON MAN read them)."""
    sc = match_scorer(world.session)
    if sc is None:
        return
    taken = taken_facts(world, sc)
    deaths: Counter = Counter()
    streak: Counter = Counter()
    frozen = []
    for f in taken:
        if f["status"] == "after_end":
            continue
        pid, killer = f["pid"], f["killer"]
        if f["kind"] == "respawn" and not f["ev"].get("operator"):
            streak[pid] = 0
        elif f["kind"] == "death":
            deaths[pid] += 1
            streak[pid] = 0
            if f["status"] == "frozen":
                frozen.append(f)
            elif killer is not None and not _friendly(world, killer, pid):
                streak[killer] += 1
    for f in frozen:
        st = sc.stats.get(f["pid"])
        if st is not None and (f["t"], "d") not in st.life_marks:
            _fail("frozen_team_kill_keeps_victim_death",
                  f"the team kill {f['key']} on {f['pid']} landed after the whistle; its death mark at "
                  f"t={f['t']} is missing from the victim's lives")
    for pid, st in sc.stats.items():
        if (st.deaths, st.streak) != (deaths.get(pid, 0), streak.get(pid, 0)):
            _fail("frozen_team_kill_keeps_victim_death",
                  f"{pid}: MC holds (deaths, streak)=({st.deaths}, {st.streak}), the facts it took say "
                  f"({deaths.get(pid, 0)}, {streak.get(pid, 0)}); team kills after the whistle: "
                  f"{[(f['key'], f['pid'], f['killer']) for f in frozen]}")


@invariant("multi_chain_monotonic")
def multi_chain_monotonic(world: World) -> None:
    """Integration review 1 (2026-09-25): a multi-kill chain only moves forward in time. A kill that
    carries a chain count of 2 or more is -CLOCK_TIE_MS to MULTI_KILL_MS after the killer's newest earlier enemy
    kill. A late kill (a flush whose t is more than CLOCK_TIE_MS older than that newest kill) is never part of a
    chain, however old it is. Read off MC's own kill list, in the order MC took the kills."""
    sc = match_scorer(world.session)
    if sc is None:
        return
    newest: dict[str, int] = {}
    for i, k in enumerate(sc.kills):
        killer = k.get("killer")
        if not killer or k.get("friendly") or k.get("frozen"):
            continue
        t, multi = int(k["t"]), int(k.get("multi", 1))
        if multi >= 2:
            last = newest.get(killer)
            if last is None or not -CLOCK_TIE_MS <= t - last <= MULTI_KILL_MS:
                _fail("multi_chain_monotonic",
                      f"kill #{i + 1} ({killer} on {k['victim']} at t={t}) carries chain {multi}, but the killer's "
                      f"newest earlier kill is at {last} (gap {None if last is None else t - last} ms, "
                      f"window -{CLOCK_TIE_MS}..{MULTI_KILL_MS})")
        newest[killer] = t if killer not in newest else max(newest[killer], t)


def _scorers_of(world: World, match_id: str) -> list:
    return [s for sid, s in world.scorers.items() if getattr(s, "match_id", None) == match_id and world.ingests.get(sid)]


# ------------------------------------------------------------------------------ end of the run
@invariant("recap_medals_equal_live_cues", when="end")
def recap_medals_equal_live_cues(world: World) -> None:
    """Integration review 3 (2026-09-25): the recap shows the medals the players heard. Every kill cue a node
    received carries the same medals as that kill in the final scorer, and the player's recap row shows each
    cued medal at least as often as it was cued (or an honour that stands for it).

    Only for a match whose scorer was never replaced by a replay (a reconcile, a resume or a frag-cap move):
    the replay judges streak medals in t order, the live path in arrival order, and A63 lets a re-scored
    recap differ from what was heard (the parent's decision on MEDIUM 3). One-way, as the other cue
    invariants: MC skips a cue by design, and a cued kill a late fact parked is not in the recap."""
    s = world.session
    sc = match_scorer(s)
    if sc is None or s.last_recap is None or len(_scorers_of(world, sc.match_id)) > 1:
        return
    final: dict[tuple[str, str, int], list[tuple[str, ...]]] = {}
    for k in sc.kills:
        if k.get("killer") and "medals" in k:
            final.setdefault((k["killer"], k["victim"], int(k["t"])), []).append(tuple(k["medals"]))
    labels = {m["key"]: m["label"] for m in MEDALS}
    alias = {m["label"]: "MULTIKILL" for m in MEDALS if m["kind"] == "multi"}
    rows = {r["player_id"]: r.get("medals") or [] for r in s.last_recap.get("rows") or []}
    for n in world.nodes:
        heard: Counter = Counter()
        for fb in n.feedback:
            if fb.get("kind") != "kill" or fb.get("player_id") is None:
                continue
            key = (str(fb["player_id"]), str(fb.get("victim")), int(fb.get("t", 0) or 0))
            if key not in final:
                continue
            got = tuple(fb.get("medals") or ())
            if got not in final[key]:
                _fail("recap_medals_equal_live_cues",
                      f"node {n.index} heard {list(got)} for {key}; the recap's kill carries {final[key]}")
            heard.update(got)
        pid = world.players[n.index]["player_id"]
        chips: dict[str, int] = {}
        for chip in rows.get(pid, []):
            base, _x, cnt = str(chip).partition(" ×")
            chips[base] = max(chips.get(base, 0), int(cnt) if cnt.isdigit() else 1)
        for key, count in heard.items():
            label = labels.get(key)
            if label is None or alias.get(label) in chips:
                continue
            if chips.get(label, 0) < count:
                _fail("recap_medals_equal_live_cues",
                      f"{pid} heard {label} {count} time(s); the recap row shows {rows.get(pid)}")


@invariant("honors_full_ledger", when="end")
def honors_full_ledger(world: World) -> None:
    """A63: MVP, SURVIVOR, IRON MAN and MULTIKILL recomputed from the facts the final scorer took (the tap
    and the ledger, never MC's rows or `post_end`), and compared with the recap's honours.

    * MVP: the top (kills - deaths, K/D, kills), with 1+ kill.
    * IRON MAN: among players who were there from go-live and whose phone reported, the fewest deaths, then
      the most kills; fewer deaths than the most.
    * MULTIKILL: the best chain (2+), then the number of chains of 2+.
    * SURVIVOR: the longest single life to the whole second (go-live, the join, a respawn or a team change to a
      death or the end), not for a silent player or one with a fact from an unsynced node, and not when
      every player ties."""
    s = world.session
    sc = match_scorer(s)
    if sc is None or s.last_recap is None or len(sc.stats) < 3:
        return
    honors = s.last_recap.get("honors") or []
    taken = [f for f in taken_facts(world, sc) if f["status"] != "after_end"]
    kills: Counter = Counter()
    deaths: Counter = Counter()
    marks: dict[str, list[tuple[int, str]]] = {}
    unsynced: set[str] = set()
    for f in taken:
        pid, killer = f["pid"], f["killer"]
        if f["kind"] in ("hit_taken", "death", "respawn", "team_change") and not f["synced"]:
            unsynced.add(pid)
        if f["kind"] == "death":
            deaths[pid] += 1
            marks.setdefault(pid, []).append((f["t"], "d"))
            if killer is not None and f["status"] != "frozen":
                kills[killer] += -1 if _friendly(world, killer, pid) else 1
        elif f["kind"] in ("respawn", "team_change"):
            marks.setdefault(pid, []).append((f["t"], "r"))
    multis: dict[str, list[int]] = {}
    for killer, _v, _t, _m, multi in medal_stream(world, world.ingests.get(id(sc), [])):
        if multi >= 2:
            multis.setdefault(killer, []).append(multi)
    pids = list(sc.stats)
    silent = set(s.last_recap.get("missing") or [])

    def top(pool, rank) -> set[str]:
        ranked = [(p, rank(p)) for p in pool]
        if not ranked:
            return set()
        best = max(r for _p, r in ranked)
        return {p for p, r in ranked if r == best}

    def kd(p: str) -> float:
        return kills[p] / max(deaths[p], 1)

    want: dict[str, set[str]] = {}
    want["mvp"] = {p for p in top(pids, lambda p: (kills[p] - deaths[p], kd(p), kills[p])) if kills[p] > 0}
    full = [p for p in pids if p not in world.late_pids and p not in silent]
    most = max((deaths[p] for p in full), default=0)
    want["iron_man"] = {p for p in top(full, lambda p: (-deaths[p], kills[p])) if deaths[p] < most}
    # a chain's length is its count when it reached 2 or more; a chain of n shows as multis 2..n
    best = {p: max(ms) for p, ms in multis.items()}
    n_chains = {p: sum(1 for m in ms if m == 2) for p, ms in multis.items()}
    want["multikill"] = top([p for p in pids if best.get(p, 0) >= 2], lambda p: (best[p], n_chains[p]))
    end = sc.end_t if sc.end_t is not None else sc.now_ms()

    def longest(p: str) -> int:
        start: int | None = max(sc.go_live_t, sc.joined_t.get(p, sc.go_live_t))
        life = 0
        for t, kind in sorted(marks.get(p, [])):
            if kind == "d":
                if start is not None:
                    life = max(life, t - start)
                start = None
            elif start is None:
                start = t
        if start is not None:
            life = max(life, end - start)
        return max(0, life)
    lives = [p for p in pids if p not in silent and p not in unsynced]
    life = {p: longest(p) for p in lives}
    sv = top(lives, lambda p: life[p] // 1000)
    want["survivor"] = sv if sv and len(sv) < len(lives) and life[next(iter(sv))] > 0 else set()
    for key, pids_want in want.items():
        have = {h["player_id"] for h in honors if h.get("key") == key}
        if have != pids_want:
            _fail("honors_full_ledger", f"{key.upper()} went to {sorted(have)}; the facts say {sorted(pids_want)} "
                                        f"(kills {dict(kills)}, deaths {dict(deaths)}, chains {multis})")


@invariant("honors_from_ledger", when="end")
def honors_from_ledger(world: World) -> None:
    """A63: the recap's awards name only rostered players under their AWARDS key and label, none under 3
    scored players, and the simple ones agree with the ledger: MOST KILLS is the top credited kill count,
    IRON MAN the fewest delivered deaths among reporting players who were there from go-live (never a hot joiner),
    and WINGMAN the top assist count on the board."""
    s = world.session
    sc = match_scorer(s)
    if sc is None or s.last_recap is None:
        return
    honors = s.last_recap.get("honors") or []
    labels = {a["key"]: a["label"] for a in AWARDS}
    rostered = {p["player_id"] for p in world.players}
    for h in honors:
        if h.get("player_id") not in rostered or labels.get(str(h.get("key"))) != h.get("award"):
            _fail("honors_from_ledger", f"an honor names no rostered player or no AWARDS row: {h}")
    if len(sc.stats) < 3:
        if honors:
            _fail("honors_from_ledger", f"{len(sc.stats)} scored player(s), yet honors {honors}")
        return
    kills, deaths, _h, _p = _expected(world, sc, world.ledger.delivered(world.nodes, sc.match_id))
    def holders(key: str) -> set[str]:
        return {h["player_id"] for h in honors if h.get("key") == key}
    top_k = max((kills.get(pid, 0) for pid in sc.stats), default=0)
    want = {pid for pid in sc.stats if kills.get(pid, 0) == top_k} if top_k > 0 else set()
    if holders("most_kills") != want:
        _fail("honors_from_ledger", f"MOST KILLS went to {sorted(holders('most_kills'))}; the ledger's top "
                                    f"({top_k} kills) is {sorted(want)}")
    im = holders("iron_man")
    if im & world.late_pids:
        _fail("honors_from_ledger", f"IRON MAN went to a hot joiner: {sorted(im & world.late_pids)}")
    silent = set(s.last_recap.get("missing") or [])       # no fact reached MC: not eligible (A63 polish)
    full = [pid for pid in sc.stats if pid not in world.late_pids and pid not in silent]
    fewest = min((deaths.get(pid, 0) for pid in full), default=0)
    if any(deaths.get(pid, 0) != fewest for pid in im):
        _fail("honors_from_ledger", f"IRON MAN went to {sorted(im)}; the fewest delivered deaths is {fewest}")
    assists = {r["player_id"]: r["assists"] for r in s.last_recap.get("rows") or []}
    top_a = max(assists.values(), default=0)
    want = {pid for pid, a in assists.items() if a == top_a} if top_a > 0 else set()
    if holders("wingman") != want:
        _fail("honors_from_ledger", f"WINGMAN went to {sorted(holders('wingman'))}; the top assists "
                                    f"({top_a}) are {sorted(want)}")


@invariant("ends_exactly_once", when="end")
def ends_exactly_once(world: World) -> None:
    """The match ended, and it ended exactly once, however many ENDs, ticks and late facts followed."""
    per = Counter(f["match_id"] for f in world.finishes)
    if world.match_id is None or per.get(world.match_id, 0) != 1:
        _fail("ends_exactly_once", f"match {world.match_id} finished {per.get(world.match_id, 0)} time(s): {world.finishes}")
    if world.session.phase != "recap":
        _fail("ends_exactly_once", f"the run ended in {world.session.phase.upper()}, not RECAP")


def _top_score(world: World, sc, kills: Counter, credits: Counter | None = None) -> int:
    """The top team (or FFA player) score. Teams come from the roster: chaos has no team-change action.
    `credits`: A65 team-only kills per team."""
    if sc.mode == "ffa":
        return max(kills.values(), default=0)
    per_team: Counter = Counter(credits or {})
    for pid, k in kills.items():
        per_team[world.team_of(pid)] += k
    return max(per_team.values(), default=0)


def _arrival_crossing(world: World, match_id: str, keys: set, cap: int) -> int | None:
    """The top score at the first moment the facts in `keys`, taken in the order MC FIRST received them (each
    scorer's tapped inputs, scorers in creation order, a key counted once), reach `cap`; None if they never
    do. A replay after a restart re-takes old facts in `t` order, so only a key's first taking counts."""
    seen: set = set()
    kills: Counter = Counter()
    credits: Counter = Counter()
    for s in _scorers_of(world, match_id):
        for f in taken_facts(world, s):
            if f["key"] in seen:
                continue
            seen.add(f["key"])            # the FIRST taking decides, even when it did not score
            if f["key"] not in keys or f["status"] != "scored" or f["kind"] != "death":
                continue
            if not f["killer"]:
                if (team := _credit_team(world, f["ev"], f["pid"])) is None:
                    continue
                credits[team] += 1        # A65: a team-only kill
            else:
                kills[f["killer"]] += -1 if _friendly(world, f["killer"], f["pid"]) else 1
            top = _top_score(world, s, kills, credits)
            if top >= cap:
                return top
    return None


@invariant("cap_ends_live_match")
def cap_ends_live_match(world: World) -> None:
    """A match still LIVE after a step holds fewer credited kills than the frag cap, by the ledger's account.
    The end check alone cannot see a cap MC held in play but never ended on, when a team kill later took the
    board back below it (polish review 2026-09-25, beside F362 l)."""
    s = world.session
    sc, facts = _current(world)
    cap = sc.frag_limit if sc is not None else None      # the scorer's cap, not the operator's draft
    if sc is None or s.phase != "live" or not cap or sc.win_by != "kills" or s.is_adopted():
        return
    kills, _d, _h, _p = _expected(world, sc, facts)
    top = _top_score(world, sc, kills, _team_credits(world, sc, facts))
    if top >= cap:
        _fail("cap_ends_live_match", f"the credited facts reach the cap ({top} >= {cap}) and the match is still live")


@invariant("frag_cap_ends_match", when="end")
def frag_cap_ends_match(world: World) -> None:
    """A frag cap reached by the credited facts ends the match at the capping kill, and a match whose
    credited facts never reach the cap is not ended by it. An operator or time end is judged on the facts
    MC held at that end: a late flush that lifts the board to the cap afterwards does not re-label it."""
    s = world.session
    sc = match_scorer(s)
    cap = sc.frag_limit if sc is not None else None      # the scorer's cap, not the operator's draft
    if sc is None or not cap or sc.win_by != "kills":
        return
    reason = next((f["reason"] for f in world.finishes if f["match_id"] == world.match_id), None)
    scores = ({pid: st.kills for pid, st in sc.stats.items()} if sc.mode == "ffa" else sc.team_scores())
    top = max(scores.values(), default=0)
    if reason == "frag_limit":
        if sc.limit_reached_t is None or sc.end_t != sc.limit_reached_t:
            _fail("frag_cap_ends_match", f"a frag-limit end froze at {sc.end_t}, the cap was reached at {sc.limit_reached_t}")
        if top < cap and not sc.cap_tie:
            _fail("frag_cap_ends_match", f"ended on the frag limit {cap} with a top score of {top}")
    elif reason in ("host", "time") and world.end_delivered is not None:
        # F362 (l): the operator's END (or the clock) stands. Facts stamped before it can still flush after
        # it and lift the board to the cap, but a late flush never re-labels the end as a frag-cap win. So
        # judge the end on the facts MC held at the end, by the ledger's account. Polish r2/r3: check them in
        # the order MC first received them as well, for EVERY such end: a flush with the capping kill and then
        # a team kill sums below the cap at every step boundary and at the end.
        crossed = _arrival_crossing(world, sc.match_id, world.end_delivered, cap)
        if crossed is not None:
            _fail("frag_cap_ends_match", f"the facts held at the end reached the cap ({crossed} >= {cap}) in "
                                         f"the order MC received them, but the match ended by {reason!r}")
        _sc, facts = _current(world)
        held = [f for f in facts if (f[0], f[1]) in world.end_delivered]
        kills, _d, _h, _p = _expected(world, sc, held)
        top_then = _top_score(world, sc, kills, _team_credits(world, sc, held))
        if top_then >= cap:
            _fail("frag_cap_ends_match", f"the board held at the end reached the cap ({top_then} >= {cap}) "
                                         f"but the match ended by {reason!r}")
    elif top >= cap:
        _fail("frag_cap_ends_match", f"the board reached the cap ({top} >= {cap}) but the match ended by {reason!r}")


@invariant("recap_equals_board", when="end")
def recap_equals_board(world: World) -> None:
    """The stored recap is the board: the rows at the whistle, plus any late facts that were still in
    the scored window. With no late facts it is exactly the board the operator saw before END."""
    s = world.session
    sc = match_scorer(s)
    if sc is None or s.last_recap is None:
        return
    def shape(rows):
        return {r["player_id"]: (r["kills"], r["deaths"], r["assists"], r["hits"]) for r in rows}
    recap = shape(s.last_recap.get("rows") or [])
    board = shape(sc.rows())
    if recap != board:
        _fail("recap_equals_board", f"the stored recap {recap} differs from the scorer's board {board}")
    before = world.board_before_end
    if before is not None and not world.late_after_end and world.finishes and \
            world.finishes[-1]["reason"] in ("host", "time"):
        pre = {pid: (r["kills"], r["deaths"], r["assists"], r["hits"]) for pid, r in before["rows"].items()}
        if pre != recap:
            diff = {pid: (pre.get(pid), recap.get(pid)) for pid in set(pre) | set(recap) if pre.get(pid) != recap.get(pid)}
            _fail("recap_equals_board", f"the recap differs from the live board at END: {diff}")


__all__ = ["LEGAL", "CLOCK_TIE_MS"]
