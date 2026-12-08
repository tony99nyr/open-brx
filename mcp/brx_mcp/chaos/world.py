"""The chaos world: one real MC stack, a field of ledger-keeping MockNodes, and what they did.

`World` is what every action and invariant receives. It holds:

* `stack`: a `ChaosStack` (the real Session + NetServer + Compiler + store), replaced in place by an
  MC restart;
* `nodes`: `ChaosNode`s, which are MockNodes that write every fact they emit into the `ledger`;
* `ledger`: the independent record of every fact the field produced. The invariants compare MC's
  scoring against it, so MC is never checked against its own bookkeeping alone;
* the evidence the invariants read: the phase history, every match finish, the board before END and
  the board on both sides of each MC restart.
"""
from __future__ import annotations

import asyncio
import copy
import json
import pathlib
import random
import secrets
import time
from typing import Any, Callable

from ..mc import envelope as E
from ..mc.mcid import b64url, mc_proof
from ..mc.mock_node import MockNode
from ..mc.scoring import Scorer
from ..mc.state import Session
from ..mc.types import Event
from .match_access import match_head, match_scorer
from .registry import Scenario
from .stack import ChaosStack, until

SETTLE_TIMEOUT_S = 4.0
TRUST_REJOIN_S = 9.5      # transport.js `reclaimRetryMs`: an untrusted dial's one patient retry after a 4003


class ChaosNode(MockNode):
    """A MockNode that records every fact it emits, and can hold its sends to reorder them."""

    def __init__(self, *a, ledger: "Ledger | None" = None, secret_fn: Callable[[], str] | None = None,
                 cf_ip: str | None = None, trust: bool = False, **kw):
        super().__init__(*a, **kw)
        self.ledger = ledger
        # A28 backhaul (`Scenario.backhaul_nodes`): the phone dials the tunnel, which stamps `Cf-Connecting-Ip`, and
        # its hello carries the join secret from the QR (MC refuses a backhaul hello without it).
        self.secret_fn = secret_fn
        if cf_ip:
            self.headers["Cf-Connecting-Ip"] = cf_ip
        # A60 (`Scenario.trust`), as transport.js `_helloBody`/`_onWelcome` do it. A VERIFY dial (autojoin after the app
        # starts, `mc_new_identity`'s relaunched phones) sends `mc_challenge` and processes nothing until `mc_proof`
        # checks out against a key it holds. Every other dial sends `mc_enroll` with this host's random nonce (F346 a),
        # kept until a key arrives, and stores the key the welcome carries. A failed proof (a NEW MC identity, F697)
        # drops the socket; the player taps JOIN, and that dial is a plain enrol dial.
        self.gun_locked = False       # F694 (`field_actions.gun_lock`): the gun went silent; the phone says so
        self.trust = trust
        self.trust_keys: list[str] = []     # transport.js keeps every key it was given (`trustKeys`)
        self.verify = False
        self._nonce: str | None = None
        self.trust_failures = 0
        self.rejoin_pending = False
        self._challenge: str | None = None
        self.kit: Any = None          # the `kit.KitGun` armed from the frames MC pushed (`kit.kit_of`)
        self.hold_events = False      # True: emit() queues the fact in the ring and sends nothing
        self.live_configs = 0         # `config` envelopes that reached this node while it was LIVE
        self.index = -1               # position in World.nodes
        self._emitted_at: dict[int, float] = {}
        self.ack_latency_s: list[float] = []   # emit -> MC's ack, per fact (a fact queued offline included)

    def hello_extra(self) -> dict:
        extra: dict = {}
        if self.secret_fn is not None:
            extra["secret"] = self.secret_fn()
        if not self.trust:
            return extra
        if self.verify:
            self._challenge = b64url(secrets.token_bytes(24))
            extra["mc_challenge"] = self._challenge
        else:
            self._nonce = self._nonce or b64url(secrets.token_bytes(24))
            extra.update(mc_enroll=True, mc_enroll_nonce=self._nonce)
        return extra

    def welcome_ok(self, body: dict) -> bool:
        if not self.trust:
            return True
        if self.verify:
            proof = body.get("mc_proof")
            if not (isinstance(proof, str) and self._challenge and any(
                    proof == mc_proof(k, self._challenge, str(body.get("session_id"))) for k in self.trust_keys)):
                self.trust_failures += 1
                # transport.js `_failVerify`: the phone stops dialling and asks the player to confirm MC. The tap
                # dials with `mc_enroll`, but MC still holds a FRESH record for this node_id from the welcome the
                # phone refused (A8), so it answers 4003; an untrusted dial waits out the stale window once
                # (`reclaimRetryMs`, about 9.5 s) and joins. Modelled as one pause of that length.
                self.verify = False
                self._paused = True
                self.rejoin_pending = True     # not a Wi-Fi drop: `reconnect` must not cut the wait short

                def rejoin() -> None:
                    self.rejoin_pending = False
                    self.reconnect()
                asyncio.get_running_loop().call_later(TRUST_REJOIN_S, rejoin)
                return False
            self.verify = False                # `_onVerified`: the dials after this one are enrol dials
            return True
        key = (body.get("mc_trust") or {}).get("key")
        if isinstance(key, str) and key:
            if key not in self.trust_keys:
                self.trust_keys.append(key)
            self._nonce = None                 # `_clearEnrollNonce`: the key arrived
        return True

    @property
    def connected(self) -> bool:      # MockNode.emit sends only when this is True
        return super().connected and not self.hold_events

    @property
    def link_up(self) -> bool:
        return super().connected

    def emit(self, ev: dict) -> int:
        online = self.connected       # a fact queued offline waits by design: it is not a latency sample
        seq = super().emit(ev)
        if online:
            self._emitted_at[seq] = time.monotonic()
        if self.ledger is not None:
            self.ledger.record(self.node_id, seq, self.ring[-1][1])
        return seq

    def _handle(self, env: dict) -> None:
        if env.get("kind") == "config" and self.arm_state == "live":
            self.live_configs += 1
        if env.get("kind") == "ack":
            hi, now = int(env["body"].get("seq_hi", 0)), time.monotonic()
            for s in [s for s in self._emitted_at if s <= hi]:
                self.ack_latency_s.append(now - self._emitted_at.pop(s))
        super()._handle(env)

    # -- gun behaviour beyond MockNode's --------------------------------------------------------
    def take_shot(self, shooter_num: int, shooter_team: int, dmg: int, words: int, group: int) -> None:
        """One trigger pull. `words` > 1 is a multi-word shot (a dual emitter): each word is its own
        `hit_taken` fact, and all of them share one `shot_group`, so accuracy counts the pull once."""
        for _ in range(words):
            if not self.alive:
                return
            absorbed = min(self.armor, dmg)
            self.armor -= absorbed
            self.hp = max(0, self.hp - (dmg - absorbed))
            self.emit({"type": "hit_taken", "shooter_num": shooter_num, "shooter_team": shooter_team,
                       "dmg": dmg, "ir_proto": 0, "shot_group": group})
            if self.hp == 0:
                self.die(shooter_num, shooter_team)

    def die_at(self, shooter_num: int, shooter_team: int, t: int) -> None:
        """Die with an explicit timestamp: two nodes calling this with one `t` is a same-tick trade."""
        if not self.alive:
            return
        self.alive = False
        self.hp = 0
        self.emit({"type": "death", "shooter_num": shooter_num, "shooter_team": shooter_team, "t": t})

    def respawn(self, resync: bool = False) -> None:
        """A new life. A kit node's gun takes the respawn burst and the life's table too (`kit.py`)."""
        super().respawn(resync)
        if self.kit is not None:
            self.kit.revive()
            self.hp, self.armor = self.kit.t.hp, self.kit.t.armor

    def send_env(self, env: dict) -> None:
        self._send(env)

    def resend(self, seq: int, ev: dict, as_batch: bool) -> None:
        """Put an already-sent fact on the wire again (a duplicate, or a reordered send)."""
        if as_batch:
            self._send(E.make_envelope("event_batch", {"events": [dict(ev, seq=seq)]}))
        else:
            self._send(E.make_envelope("event", ev, seq=seq))


class Ledger:
    """Every fact the field emitted, keyed by (node_id, seq). Independent of MC."""

    def __init__(self) -> None:
        self.facts: dict[tuple[str, int], dict] = {}
        self.order: list[tuple[str, int]] = []

    def record(self, node_id: str, seq: int, ev: dict) -> None:
        key = (node_id, seq)
        if key not in self.facts:
            self.order.append(key)
        self.facts[key] = dict(ev)

    def delivered(self, nodes: list[ChaosNode], match_id: str | None = None) -> list[tuple[str, int, dict]]:
        """Facts MC has acknowledged (no longer in their node's ring), in emit order."""
        pending = {(n.node_id, s) for n in nodes for s, _ in n.ring}
        out = []
        for key in self.order:
            if key in pending:
                continue
            ev = self.facts[key]
            if match_id is not None and ev.get("match_id") != match_id:
                continue
            out.append((key[0], key[1], ev))
        return out


# ---------------------------------------------------------------------------- the scorer's input tap
# `medals_track_credited_kills` needs what MC's scorer was FED, in the order it was fed: medals are
# order-sensitive (a chain, a streak, first blood), and a drop, a flush, a reorder or a restart's replay
# all change the order in which MC takes the facts. The tap records each call's INPUTS (the node, the
# seq, the fact, t_recv, the batch re-base, the caller's suppress flag, the node's A5.7 sync state, the
# scorer's end_t and its frag-cap whistle `cap_recv` at that moment) plus MC's verdict ("scored", "dup", "post_end", ...). It records no medal, streak or
# chain: the invariant derives those itself. It wraps the class method, so the replays that build a
# scorer inside `Session._build_scorer` and `Session._replay` are recorded too.
_TAPPED: list["World"] = []
_ORIG_INGEST = Scorer.ingest


def _tapped_ingest(self: Scorer, node_id: str, ev: Event, t_recv: int, *, rebase: int | None = None,
                   suppress_awards: bool = False, seq: int | None = None) -> str:
    entry = {"node_id": node_id, "seq": seq, "ev": dict(ev),
             "t_recv": t_recv, "rebase": rebase, "suppress": suppress_awards,
             "synced": bool(self.synced_at_lobby.get(node_id, False)),
             # F474: MC's verdict on the node's clock at this call (an input the scorer consulted): a node whose
             # wall clock stepped after its sync is scored at arrival, not at its own `t`
             "stepped": self.is_stepped(node_id, ev, int(ev.get("t", t_recv)), t_recv),
             # the end freeze and the frag-cap whistle AS THIS CALL SAW THEM (both inputs, not verdicts), so
             # an oracle can judge "after the end" and "a team kill after the whistle" without `post_end`
             "end_t": self.end_t, "cap_recv": self.cap_recv}
    entry["result"] = _ORIG_INGEST(self, node_id, ev, t_recv, rebase=rebase, suppress_awards=suppress_awards, seq=seq)
    for w in _TAPPED:
        w.scorers.setdefault(id(self), self)          # held, so an id is never reused inside a run
        w.ingests.setdefault(id(self), []).append(entry)
    return entry["result"]


def _tap_on(world: "World") -> None:
    if not _TAPPED:
        setattr(Scorer, "ingest", _tapped_ingest)
    assert not _TAPPED, "the ingest tap observes ONE World at a time (it broadcasts to every tapped World)"
    _TAPPED.append(world)


def _tap_off(world: "World") -> None:
    if world in _TAPPED:
        _TAPPED.remove(world)
    if not _TAPPED:
        setattr(Scorer, "ingest", _ORIG_INGEST)


class World:
    def __init__(self, sc: Scenario, seed: int, workdir: pathlib.Path, *, nodes: int | None = None):
        self.scenario = sc
        self.seed = seed
        self.loaded_cfg: str | None = None   # the config id `operator_load` announced (`expect_loaded`)
        self.rng = random.Random(seed)
        self.workdir = pathlib.Path(workdir)
        self.n_nodes = nodes or sc.nodes
        self.ledger = Ledger()
        self.nodes: list[ChaosNode] = []
        self.players: list[dict] = []            # the roster as added (player_id, player_num, team_id)
        self.stack: ChaosStack | None = None
        # the real `Store.match_started`, parked by `archive_fail_start` and put back by `archive_late_retired`
        self.archive_original_start: Callable[[str, dict, int], None] | None = None
        self.phase_log: list[tuple[int, str]] = []   # (MC generation, phase), each change once
        self.transitions: list[tuple[str, str, str]] = []   # (from, to, how) -- how: "run" | "resume"
        self.finishes: list[dict] = []           # one row per Session._finish call
        self.restart_checks: list[dict] = []     # the board before and after each MC restart
        self.board_before_end: dict | None = None
        self.late_after_end = 0                  # facts delivered after the match ended
        self.end_delivered: set[tuple[str, int]] | None = None   # facts MC held when the operator ended it
        self.ended = False
        self.match_id: str | None = None
        self.step = 0
        self.shot_group = 0
        self.late_joins = 0
        self.late_pids: set[str] = set()         # A63: hot joiners, who may not hold IRON MAN
        self.timings: list[tuple[str, float]] = []           # (action, seconds incl. settle)
        self.tick_errors: list[str] = []                   # Session.tick() exceptions, for an invariant
        self._resuming = False
        self.stale_facts: list[tuple[str, int, int]] = []   # (node_id, seq, MC generation at emit)
        self._tick_task: asyncio.Task | None = None
        self.possession: dict[int, dict[int, int]] = {}   # node index -> tid -> cumulative ms sent
        self.scorers: dict[int, Scorer] = {}                # id -> every Scorer the tap saw fed
        self.ingests: dict[int, list[dict]] = {}            # id -> that Scorer's inputs, in order
        self.timeline_t0: int | None = None                 # `timed_kill`'s zero, set by its first use
        # F357: every kill cue MC sent, as {match_id, player_id, victim, t, sent_ms} (the Session's MC clock), for
        # `no_kill_cue_after_end`. Recorded where MC pushes it (`Session._feedback`), not where a node receives it.
        self.kill_cues: list[dict] = []
        self.expected_hold_target_s: int | None = None
        self.hold_target_recorded = False
        self.expected_mode_params: dict | None = None
        self.match_starts: list[dict] = []
        self.station_restores: list[dict] = []
        self.station_nodes: dict[str, MockNode] = {}
        self.station_ids: dict[str, str] = {}
        self.favourite_ids: dict[str, str] = {}
        # The operator's own record of what each favourite was saved with (never MC's game_pick).
        self.favourite_intents: dict[str, dict] = {}
        # Every match setting the operator REQUESTED, merged in request order (the oracle for picks).
        self.requested_match: dict = {}
        # Each station as the operator assigned it, captured before any departure: {nid: {kind, team, preset,
        # assignment}}. RESTORE must bring back the same kind, team, item and range.
        self.station_assigned: dict[str, dict] = {}
        # Real pickups a phone sent after the item's (re)spawn: {nid, num, by_station, judged}.
        self.pickup_expectations: list[dict] = []
        # F471: the retired match a late fact was flushed into after the archive rollover.
        self.retired_flushed: str | None = None
        self.field_joined = False
        self.kit_shots: list[dict] | None = None   # `kit.py`: every kit shot (None = not a kit run)
        self.kit_oracle: dict = {}
        self.benched: set[int] = set()           # player indices the operator stood down before START

    # ------------------------------------------------------------------ setup / teardown
    @property
    def session(self) -> Session:
        assert self.stack is not None
        return self.stack.session

    def team_ids(self) -> list[str]:
        return [t["team_id"] for t in self.session.teams]

    def tid(self, team_id: str | None) -> int:
        t = self.session.team(team_id)
        return int(t["tid"]) if t else 0

    async def setup(self) -> None:
        sc = self.scenario
        _tap_on(self)
        self.stack = ChaosStack(sc.mode, sc.time_limit_s, self.workdir,
                                real_armory=sc.real_armory, real_stations=sc.real_stations,
                                node_count=self.n_nodes, backhaul=bool(sc.backhaul_nodes), trust=sc.trust, **sc.config)
        self.stack.node_cls = ChaosNode
        await self.stack.__aenter__()
        self._hook(self.session)
        if sc.setup_script is None:
            await self.join_field()
            await self.start_match()

    async def join_field(self) -> None:
        if self.field_joined:
            return
        teams = self.team_ids()
        for i in range(self.n_nodes):
            self._add_player(i, self._team_for(i, teams))
        # connected together, then kept in index order (World.nodes[i] is player i's node)
        self.nodes = sorted(await asyncio.gather(*[self._connect(i) for i in range(self.n_nodes)]),
                            key=lambda n: n.index)
        assert self.stack is not None
        if not await self.stack.wait_ready(8.0):
            raise RuntimeError(f"field never went ready: {self.session.readiness()['board'][:3]}")
        self.field_joined = True

    async def start_match(self) -> None:
        if not self.field_joined:
            await self.join_field()
        if self.session.lobby_pushed:
            if not await until(self.session.all_acked, 6.0):
                raise RuntimeError("resumed LOBBY field did not ack its config")
            info = self.session.start(runway_s=1)
        else:
            assert self.stack is not None
            info = await self.stack.push_and_start(runway_s=1)
        self.match_id = info["match_id"]
        self.match_starts.append({"match_id": self.match_id, "mode": self.session.config["mode"],
                                  "config": copy.deepcopy(self.session.config)})
        self._tick_task = asyncio.create_task(self._ticker())
        if not await until(lambda: all(n.arm_state == "live" and n.alive for n in self.nodes if n.index not in self.benched)
                           and self.session.phase == "live", 8.0):
            raise RuntimeError("the field never went live")

    def _team_for(self, i: int, teams: list[str]) -> str:
        """Round robin, or `Scenario.team_split` in roster order (the first N players on the first team...)."""
        split = self.scenario.team_split
        if split:
            edge = 0
            for k, size in enumerate(split):
                edge += size
                if i < edge:
                    return teams[k % len(teams)]
        return teams[i % len(teams)]

    def _add_player(self, i: int, team_id: str) -> None:
        assert self.stack is not None
        gun_id = f"SN-{i:02d}" if self.scenario.real_armory else f"GUN-{i:02d}"
        kw = {}
        if self.scenario.kits:
            from .kit import draw_kit
            kw["loadout"] = draw_kit(self.session, i, random.Random(f"kit-{self.seed}-{i}"))
        p = self.stack.add_player(f"P{i:02d}", gun_id, team_id=team_id, **kw)
        self.players.append({"player_id": p["player_id"], "player_num": p["player_num"], "team_id": p["team_id"]})

    async def _connect(self, i: int) -> ChaosNode:
        assert self.stack is not None
        gun_name = f"CHAOS-{i:02d}-C{i:03d}" if self.scenario.real_armory else f"GUN-{i:02d}"
        sc, kw = self.scenario, {}
        if i in sc.backhaul_nodes:
            kw.update(secret_fn=lambda: self.session.join_secret, cf_ip=f"203.0.113.{10 + i}")
        if sc.trust:
            kw.update(trust=True, node_id=f"node-chaos{i:02d}")
        if sc.kits:      # the shipped release: the catalogue's newer weapons need an app that can run them
            from ..mc.fakes import fake_app_ver
            kw["app_ver"] = fake_app_ver()
        node = await self.stack.connect_node(gun_name, heartbeat_ms=100, ledger=self.ledger, **kw)
        assert isinstance(node, ChaosNode)
        node.index = i
        return node

    async def late_join(self) -> int:
        i = len(self.players)
        teams = self.team_ids()
        self._add_player(i, self._team_for(i, teams))
        self.late_pids.add(self.players[-1]["player_id"])
        node = await self._connect(i)
        self.nodes.append(node)
        await until(lambda: node.arm_state == "live" and node.alive, 4.0)
        return i

    async def _ticker(self) -> None:
        # `__main__` runs `Session.tick()` about once a second; faster here so a run does not wait on it.
        while True:
            try:
                # not while MC restarts: a stopped or crashed MC does not tick, and the old Session ticked during the
                # restart's await could end the match after the new MC had read the snapshot (a phone-timed target)
                if self.stack is not None and not self._resuming:
                    self.stack.session.tick()
            except Exception as e:     # recorded for `tick_never_raises`; the loop goes on, as `api.py`'s does
                self.tick_errors.append(f"{type(e).__name__}: {e}")
            await asyncio.sleep(0.05)

    async def teardown(self) -> None:
        _tap_off(self)
        if self._tick_task:
            self._tick_task.cancel()
            try:
                await self._tick_task
            except (asyncio.CancelledError, Exception):
                pass
        if self.stack is not None:
            await self.stack.__aexit__(None, None, None)

    # ------------------------------------------------------------------ evidence hooks
    def _hook(self, s: Session, how: str = "run") -> None:
        gen = self.stack.generation if self.stack else 0
        last = {"phase": s.phase}
        self.phase_log.append((gen, s.phase))

        def changed() -> None:
            if s.phase != last["phase"]:
                if not self._resuming:      # a resume's own moves are one "resume" transition
                    self.transitions.append((last["phase"], s.phase, "run"))
                last["phase"] = s.phase
                self.phase_log.append((gen, s.phase))
        s.on_change(changed)
        orig = s._finish

        def finish(**kw) -> None:   # `resuming=True` when a resume ends the match (a target crossed while MC was down)
            head, scorer = match_head(s), match_scorer(s)
            self.finishes.append({"gen": gen, "phase": s.phase, "reason": s.end_reason, "at_ms": s.now_ms(),
                                  "mono": time.monotonic(),   # F451: the ORDER across a clock step (MC's clock can step back)
                                  "match_id": (head or {}).get("match_id") or (scorer.match_id if scorer else None),
                                  "step": self.step})
            orig(**kw)
        setattr(s, "_finish", finish)      # every internal `self._finish()` now goes through here
        net, orig_push = s.net, s.net.push

        def push(node_id, kind, body, *a, **kw):
            if kind == "feedback" and isinstance(body, dict) and body.get("kind") == "kill":
                scorer = match_scorer(s)
                self.kill_cues.append({"match_id": scorer.match_id if scorer else None, "player_id": body.get("player_id"),
                                       "victim": body.get("victim"), "t": body.get("t"), "sent_ms": s.now_ms(), "phase": s.phase,
                                       "mono": time.monotonic(),
                                       # the frag cap that had FROZEN the match when this cue left (None = none yet): a
                                       # same-batch cue after the cap leaves before the finish, so `sent_ms` cannot show it
                                       "cap_t": (scorer.limit_reached_t if scorer is not None and scorer.limit_reached_t is not None
                                                 and scorer.end_t is not None and scorer.end_t <= scorer.limit_reached_t else None)})
            return orig_push(node_id, kind, body, *a, **kw)
        setattr(net, "push", push)
        self._last_phase = last

    async def restart_mc(self, crash: bool = False) -> None:
        assert self.stack is not None
        before = self.board()
        old_phase = self.session.phase
        state_before = self._state()
        # The new session is hooked BEFORE it resumes, so a match that finishes during the resume is
        # counted. The board read right after is the one rebuilt from the snapshot and the stored facts,
        # before any node says hello to the new MC.
        self._resuming = True
        try:
            resumed = await self.stack.restart_mc(crash=crash, on_session=self._hook)
        finally:
            self._resuming = False
        after = self.board()
        self.restart_checks.append({"step": self.step, "before": before, "after": after,
                                    "phase_before": old_phase, "resumed": resumed, "crash": crash,
                                    "state_before": state_before, "state_after": self._state()})
        self.transitions.append((old_phase, self.session.phase, "resume"))
        utility_up = [n for n in self.station_nodes.values() if not n._paused]
        if utility_up and not await until(lambda: all(n.connected for n in utility_up), 4.0):
            raise RuntimeError("utility station did not reconnect after MC restart")

    def mark_end(self) -> None:
        """Called by a terminal action, after settling and before it ends the match."""
        self.board_before_end = self.board()
        self.end_delivered = {(n, s) for n, s, _ in self.ledger.delivered(self.nodes)}

    # ------------------------------------------------------------------ views
    def _state(self) -> dict:
        """T2: the whole `/api/state` the console reads, as JSON would carry it."""
        return json.loads(json.dumps(self.session.snapshot(), default=str))

    def board(self, s: Session | None = None) -> dict:
        s = s or self.session
        sc = match_scorer(s)
        rows = {r["player_id"]: {"kills": r["kills"], "deaths": r["deaths"], "assists": r["assists"],
                                 "hits": r["hits"], "team_id": r["team_id"]}
                for r in (sc.rows() if sc else [])}
        return {"phase": s.phase, "match_id": sc.match_id if sc else None, "rows": rows,
                "post_end": len(sc.post_end) if sc else 0}

    def num_to_pid(self) -> dict[int, str]:
        return {p["player_num"]: p["player_id"] for p in self.players}

    def team_of(self, pid: str) -> str | None:
        return next((p["team_id"] for p in self.players if p["player_id"] == pid), None)

    def alive_nodes(self) -> list[ChaosNode]:
        # a locked gun (F694) hears no hit and fires nothing until it is power-cycled
        return [n for n in self.nodes if n.alive and n.arm_state == "live" and not n.gun_locked]

    def dead_nodes(self) -> list[ChaosNode]:
        return [n for n in self.nodes if not n.alive and n.arm_state == "live" and n.link_up]

    def offline_nodes(self) -> list[ChaosNode]:
        return [n for n in self.nodes if n._paused and not n.rejoin_pending]

    # ------------------------------------------------------------------ settling
    async def settle(self, timeout: float = SETTLE_TIMEOUT_S) -> bool:
        """Wait until every node that is up has had all its facts acknowledged and MC has caught up.

        A node that is offline (dropped on purpose) keeps its ring; that is the point of the drop."""
        def quiet() -> bool:
            for n in self.nodes:
                if n._paused or n.hold_events:
                    continue
                if not n.link_up or n.ring:
                    return False
            return True
        ok = await until(quiet, timeout, step=0.01)
        # One more loop turn, so an ack's consequences (score pushes, feed) have run.
        await asyncio.sleep(0)
        return ok

    def now_ms(self) -> int:
        return int(time.time() * 1000)


def describe(params: dict[str, Any]) -> str:
    return " ".join(f"{k}={v}" for k, v in params.items())
