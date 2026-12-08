"""MockNode — a scriptable phone-node stand-in over the real wire (contracts.md §5, net.md).

Used by the M-NET tests, by the MC/UI lanes to demo without phones, and by Tony at the bench:

    .venv/bin/python -m brx_mcp.mc.mock_node ws://192.168.1.10:8765/ws --gun GUN-A --tail 3D4F

then type `hit 19 2 9`, `die 19 2`, `respawn`, `drop`, `up`, `status`, `quit`.

Behaviour follows the spec's node (the checks it shares with the server and the other fakes are
fake_invariants.json + tests/test_fake_invariants.py): persisted node_id + seq counter, hello{seq_next} → welcome
(adopts seq_hi, stores the hydrated context), bind by advert name, live-only status heartbeat,
a persisted-fact ring flushed as event_batch on reconnect and pruned on ack, NTP-lite offset,
lifecycle transitions on start/end. It writes no BLE — the "gun" is a few numbers.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import random
import sys
import time
import uuid
from typing import Any

from . import envelope as E
from . import frames as _frames      # A36: answer a head write the way a tagger does
from .types import APP_MAJOR, APP_MINOR, CLOCK_STEP_MS, STATUS_HEARTBEAT_MS

log = logging.getLogger("brx.mc.mock_node")

# F121 polish review #2 (2026-09-18): a real, PARSABLE, current version -- computed from
# APP_MAJOR/APP_MINOR so it never goes stale the way a hardcoded literal would (same reasoning as
# `fakes.fake_app_ver`). The old literal `"mock-0.1"` was UNPARSABLE, which `_bind`/`_hydrate` now
# withhold `frames`/`start` for on a bound node (the F121 hot-join/welcome gate), so every MockNode in
# the suite silently stopped receiving a match the day that gate landed. A caller that specifically
# wants to script an incompatible/unparsable node still passes `app_ver=` itself.
_DEFAULT_MOCK_APP_VER = f"{APP_MAJOR}.{APP_MINOR}.0"


class MockNode:
    def __init__(self, url: str, *, node_id: str | None = None, gun_name: str = "GUN-A",
                 gun_tail: str = "3D4F", gun_fw: str = "v4.32", node_type: str = "phone",
                 app_ver: str = _DEFAULT_MOCK_APP_VER, gun_echo: str | None = "$LCD,0,0,0,0,0,0,*",
                 heartbeat_ms: int = STATUS_HEARTBEAT_MS, max_hp: int = 45, max_armor: int = 70,
                 backoff_cap_s: float = 10.0, prior_utility: dict[str, str] | None = None,
                 sync_ms: int = 5000, no_config: bool = False, report_pending: bool = True):
        self.url = url
        self.no_config = no_config   # F549: ack a push `err: "no_config"`, as the phone does when the gun loaded nothing
        self.report_pending = report_pending   # False models an older phone that omits the count
        self.node_id = node_id or f"mock-{uuid.uuid4().hex[:6]}"
        self.gun_name, self.gun_tail, self.gun_fw = gun_name, gun_tail, gun_fw
        self.node_type, self.app_ver = node_type, app_ver
        self.prior_utility = prior_utility
        self.prior_utility_consumed = False
        self.gun_echo = gun_echo
        self.extra_status: dict[str, Any] = {}   # extra heartbeat fields a test or the e2e stand-ins add (O6 `outbox_lost`, O10 `actions_dropped`)
        self.config_id: str | None = None       # A36: the head this node is holding
        self.spawn_ammo: tuple[int, int] | None = None
        self.heartbeat_ms = heartbeat_ms
        self._forced = 0                  # clock.js `_forced`: samples owed to a forced re-sync burst (F474)
        self._burst_extra = 0             # F477: replacement time_req sent for this reconnect burst (transport.js)
        self._samples = 0                 # round trips taken (clock.js `sampleCount`)
        self._recon: dict | None = None   # F477: a reconnect burst on a synced clock (clock.js `_recon`)
        self._burst_best: tuple[float, float] | None = None   # (rtt, offset) of the best burst sample so far
        self._rtts: list[float] = []
        self.ignore_resync = False    # F474 chaos: True = a phone that never answers `control{clock_resync}`
        self.sync_ms = sync_ms        # F474: the phone's `_periodicSync` cadence (transport.js syncIntervalMs)
        self.max_hp, self.max_armor = max_hp, max_armor
        self.backoff_cap_s = backoff_cap_s
        self.headers: dict[str, str] = {}   # extra upgrade-request headers (chaos: a backhaul phone's Cf-Connecting-Ip)

        # persisted-node state
        self.seq_next = 1
        self.ring: list[tuple[int, dict]] = []      # (seq, event) un-acked facts
        self.context: dict[str, Any] = {}           # welcome.node / assign / config / start
        self.player_id: str | None = None
        self.player_num: int = 0
        self.match_id: str | None = None
        self.go_live_t: int | None = None
        self._start_seq = None
        self.time_limit_s: int | None = None
        self.offset_ms = 0.0
        self.synced = False
        self.session_id: str | None = None
        self.seq_hi_seen = 0
        self.node_key: str | None = None      # A8: per-node secret to re-claim a live node_id/gun

        # gun state
        self.arm_state = "connected"
        self.hp, self.armor, self.ammo = max_hp, max_armor, 36
        self.alive = False
        self.shots = 0
        self.battery = 90
        self.preflight = {"ssid_ok": True, "mc_reachable": True, "auto_join_ok": True,
                          "cellular_off": True, "dnd_on": True, "phone_batt": 80,
                          "screen_on": True, "foreground": True, "gun_linked": True,
                          "headset_ok": True}

        # inbox for tests / REPL
        self.received: list[dict] = []
        self.feedback: list[dict] = []
        self.controls: list[dict] = []
        self.tutorials: list[dict] = []
        self.configs: list[dict] = []
        self.loadout_acks: list[dict] = []      # A10: every `loadout_ack` received, in order
        self.starts: list[dict] = []
        self.acks: list[int] = []
        self.applies: list[dict] = []          # A6 `apply{frames, reason?}` downlinks (recorded, not "written")
        self.time_res: list[dict] = []

        self._ws = None
        self._task: asyncio.Task | None = None
        self._paused = False
        self._closed = False
        self._connected = asyncio.Event()
        self._welcomed = asyncio.Event()
        self._sending: set[asyncio.Task] = set()   # F458: frames handed to the socket but not yet written
        self.reconnects = 0

    # ---------------- public API ----------------
    @property
    def connected(self) -> bool:
        return self._ws is not None and self._welcomed.is_set()

    def synced_now(self) -> int:
        return int(time.time() * 1000 + self.offset_ms)

    def hello_extra(self) -> dict[str, Any]:
        """Fields a subclass adds to every hello (the chaos phones' A60 trust challenge, a backhaul join secret)."""
        return {}

    def welcome_ok(self, body: dict) -> bool:
        """False drops the socket before the welcome is applied (a phone whose `mc_proof` fails, transport.js
        `_onWelcome`). The base node trusts every welcome."""
        return True

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"mock-node-{self.node_id}")

    async def wait_connected(self, timeout: float = 5.0) -> None:
        await asyncio.wait_for(self._welcomed.wait(), timeout)

    async def close(self) -> None:
        self._closed = True
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def disconnect(self) -> None:
        """Simulate walking out of range: drop the socket and stop reconnecting until reconnect()."""
        self._paused = True
        ws, self._ws = self._ws, None
        self._welcomed.clear()
        self._connected.clear()
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()

    def reconnect(self) -> None:
        self._paused = False

    def emit(self, ev: dict) -> int:
        """Queue a persisted fact (hit_taken/death/respawn/team_change) with the next seq."""
        seq = self.seq_next
        self.seq_next += 1
        ev = dict(ev)
        ev.setdefault("t", self.synced_now())
        ev.setdefault("match_id", self.match_id)
        ev.setdefault("node_id", self.node_id)
        ev.setdefault("player_id", self.player_id)
        self.ring.append((seq, ev))
        if self.connected:
            self._send(E.make_envelope("event", ev, seq=seq))
        return seq

    # scripted gun behaviour
    def take_hit(self, shooter_num: int, shooter_team: int, dmg: int = 9, ir_proto: int = 0) -> bool:
        """False when the node is dead and sent nothing (T5: a harness must not answer `ok` for no frame)."""
        if not self.alive:
            return False
        absorbed = min(self.armor, dmg)
        self.armor -= absorbed
        self.hp = max(0, self.hp - (dmg - absorbed))
        self.emit({"type": "hit_taken", "shooter_num": shooter_num, "shooter_team": shooter_team,
                   "dmg": dmg, "ir_proto": ir_proto})
        if self.hp == 0:
            self.die(shooter_num, shooter_team)
        return True

    def die(self, shooter_num: int, shooter_team: int) -> bool:
        """False when the node is already dead and sent nothing."""
        if not self.alive:
            return False
        self.alive = False
        self.hp = 0
        self.emit({"type": "death", "shooter_num": shooter_num, "shooter_team": shooter_team})
        return True

    def respawn(self, resync: bool = False) -> None:
        self.alive = True
        self.hp, self.armor, self.ammo = self.max_hp, self.max_armor, 36
        ev: dict[str, Any] = {"type": "respawn"}
        if resync:
            ev["resync"] = True
        self.emit(ev)

    def fire(self, rounds: int = 1) -> None:
        n = min(rounds, self.ammo) if self.alive else 0
        self.ammo -= n
        self.shots += n

    def team_change(self, tid: int) -> None:
        self.emit({"type": "team_change", "tid": tid})

    def send_loadout_request(self, slot: str, kind: str, rid: str | None = None, try_: bool = False) -> None:
        """A10 §4.2: pick <slot> <id> [try] — `kind` ∈ weapon|perk|none; slot ∈ primary|secondary|perk (A14)."""
        body = {"node_id": self.node_id, "player_id": self.player_id, "slot": slot, "kind": kind}
        if rid:
            body["id"] = rid
        if try_:
            body["try"] = True
        self._send(E.make_envelope("loadout_request", body))

    def send_loadout_browse(self, open_: bool = True) -> None:
        self._send(E.make_envelope("loadout_browse", {"node_id": self.node_id, "player_id": self.player_id, "open": bool(open_)}))

    def send_ready(self, ready: bool = True) -> None:
        self._send(E.make_envelope("ready", {"node_id": self.node_id, "player_id": self.player_id,
                                             "ready": ready}))

    def send_raw(self, text: str) -> None:
        """Test hook: push arbitrary bytes onto the socket (malformed-frame tests)."""
        if self._ws is not None:
            asyncio.create_task(self._ws.send(text))

    def send_status(self) -> bool:
        """One status envelope now, as the heartbeat sends it (T5: a harness's `status`/`lost` change must not wait for
        the next beat). `flush()` then waits until it is on the socket. False when the node is not welcomed on a socket
        (dropped, or reconnecting and not yet bound)."""
        if not self.connected:
            return False
        self._send(E.make_envelope("status", self.status_body(), t=self.synced_now()))
        return True

    def status_body(self) -> dict:
        body = {
            "node_id": self.node_id, "player_id": self.player_id, "match_id": self.match_id,
            "hp": self.hp, "armor": self.armor, "ammo": self.ammo, "alive": self.alive,
            "shots": self.shots, "battery": self.battery, "fw": self.gun_fw,
            "arm_state": self.arm_state, "synced": self.synced, "dropped": 0,
            "preflight": dict(self.preflight),
            "pool_src": "gun",                                               # A37/R2-3: this node's pool IS the gun's word
            **({"config_id": self.config_id} if self.config_id else {}),     # A36
            **self.extra_status,
        }
        if self.report_pending and self.arm_state == "kitted" and self.match_id:
            body["pending"] = len(self.ring)
        if self.arm_state == "armed" and self.go_live_t:
            body["t_minus_ms"] = max(0, self.go_live_t - self.synced_now())
        return body

    # ---------------- internals ----------------
    def _send(self, env: dict) -> None:
        if self._ws is None:
            return
        text = E.encode(env)
        ws = self._ws

        async def _go():
            with contextlib.suppress(Exception):
                await ws.send(text)

        # F458: kept until it is sent, so flush() can wait for it (a command answers only once its frames are out)
        task = asyncio.create_task(_go())
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    async def wait_live(self, match_id: str, timeout: float = 20.0) -> None:
        """Wait until this node plays `match_id`: its `start` applied and its own engine tick past go-live (`alive`). A
        harness that fires `die` as soon as MC reports LIVE races both under load, and `die` on a node not yet alive
        sends nothing, so MC never hears the kill (F489)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while not (self.match_id == match_id and self.arm_state == "live" and self.alive):
            if loop.time() > end:
                raise TimeoutError(f"{self.node_id} not live in {match_id} (holds {self.match_id}, {self.arm_state}, "
                                   f"alive={self.alive})")
            await asyncio.sleep(0.02)

    async def flush(self) -> None:
        """Wait until every frame queued so far has been handed to the socket."""
        while self._sending:
            await asyncio.gather(*list(self._sending), return_exceptions=True)

    async def _run(self) -> None:
        from websockets.asyncio.client import connect
        attempt = 0
        while not self._closed:
            if self._paused:
                await asyncio.sleep(0.05)
                continue
            try:
                async with connect(self.url, ping_interval=None, max_size=E.MAX_ENVELOPE_BYTES + 1024,
                                   compression=None, open_timeout=3,
                                   additional_headers=self.headers or None) as ws:
                    self._ws = ws
                    self._connected.set()
                    attempt = 0
                    await self._session(ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.debug("node %s link error: %s", self.node_id, e)
            finally:
                self._ws = None
                self._welcomed.clear()
                self._connected.clear()
            if self._closed or self._paused:
                continue
            attempt += 1
            self.reconnects += 1
            delay = min(self.backoff_cap_s, 0.05 * (2 ** min(attempt, 8)))
            await asyncio.sleep(delay * random.uniform(0.8, 1.2))

    async def _session(self, ws) -> None:
        hello = {"node_id": self.node_id, "node_type": self.node_type, "app_ver": self.app_ver,
                 "gun": {"name": self.gun_name, "tail": self.gun_tail, "fw": self.gun_fw},
                 "seq_next": self.seq_next}
        if self.node_key:
            hello["node_key"] = self.node_key
        if self.prior_utility:
            hello["prior_utility"] = self.prior_utility
        hello.update(self.hello_extra())
        await ws.send(E.encode(E.make_envelope("hello", hello)))
        raw = await asyncio.wait_for(ws.recv(), 5)
        env = E.decode(raw, direction="mc")
        if env["kind"] != "welcome":
            raise RuntimeError(f"expected welcome, got {env['kind']}")
        if not self.welcome_ok(env["body"]):
            raise RuntimeError("welcome refused by the node (hello_extra/welcome_ok)")
        self.prior_utility_consumed = env["body"].get("prior_utility_consumed") is True
        self._apply_welcome(env["body"])
        await ws.send(E.encode(E.make_envelope("bind", {
            "node_id": self.node_id, "player_id": self.player_id,
            "gun_name": self.gun_name, "gun_tail": self.gun_tail})))
        self._welcomed.set()
        # clock burst
        self._start_reconnect_burst()
        for _ in range(5):
            await ws.send(E.encode(self._time_req()))
        # flush backlog
        if self.ring:
            events = [dict(ev, seq=seq) for seq, ev in self.ring]
            for i in range(0, len(events), 200):
                await ws.send(E.encode(E.make_envelope("event_batch", {"events": events[i:i + 200]})))
        hb = asyncio.create_task(self._heartbeat())
        tick = asyncio.create_task(self._engine_tick())
        sync = asyncio.create_task(self._periodic_sync())
        try:
            async for raw in ws:
                try:
                    env = E.decode(raw, direction="mc")
                except E.EnvelopeError as e:
                    log.debug("bad MC frame: %s", e)
                    continue
                self._handle(env)
        finally:
            hb.cancel()
            tick.cancel()
            sync.cancel()

    def _apply_welcome(self, body: dict) -> None:
        self.session_id = body.get("session_id")
        self.welcome_body = body          # F659: the last welcome, for tests
        if body.get("node_key"):
            self.node_key = body["node_key"]
        seq_hi = int(body.get("seq_hi", 0))
        self.seq_hi_seen = seq_hi
        self.seq_next = max(self.seq_next, seq_hi + 1)
        server_t = body.get("server_t")
        if isinstance(server_t, (int, float)):
            if self._samples == 0:       # clock.js `seed`: only before any round trip
                self.offset_ms = server_t - time.time() * 1000
            # clock.js: a seed "does not count as synced" (synced() needs a sample); `_take_time_res` sets it on the
            # first real round trip (brx5's T4 clock cases, 2026-10-10)
        node = body.get("node")
        if isinstance(node, dict):
            self.context.update(node)
            self._absorb_context(node)

    def _absorb_context(self, node: dict) -> None:
        player = node.get("player")
        if isinstance(player, dict):
            self.player_id = player.get("player_id", self.player_id)
            self.player_num = int(player.get("player_num", self.player_num) or 0)
            if self.arm_state in ("idle", "connected"):
                self.arm_state = "kitted"
        config = node.get("config")
        if isinstance(config, dict):
            self.time_limit_s = config.get("time_limit_s")
            hp = (config.get("health") or {}).get("max_hp")
            ar = (config.get("health") or {}).get("max_armor")
            if hp:
                self.max_hp = int(hp)
            if ar:
                self.max_armor = int(ar)
            self.config_id = config.get("config_id") or self.config_id
            if node.get("frames") and self.arm_state == "kitted":
                self.arm_state = "lobby"
        head = (node.get("frames") or {}).get("head")
        if head:
            # A36: the pool and the magazine THIS head arms, read back off the frames MC sent. The
            # mock used to invent 45/70 from `config.health` and echo `$LCD,0,0,0,0,0,0,*`, so it
            # agreed with MC by construction rather than by having taken the write -- and a
            # per-player override or a `body_armor` perk would have made it disagree while a real
            # gun agreed.
            if (pool := _frames.head_pool(head)) is not None:
                self.max_hp, self.max_armor = pool
            self.spawn_ammo = _frames.head_spawn_ammo(head)
        start = node.get("start")
        if isinstance(start, dict):
            self._apply_start(start)

    def _apply_start(self, body: dict) -> None:
        seq = body.get("seq")
        if self.match_id == body.get("match_id") and self._start_seq == seq:
            return                        # A5.6: a same-seq re-push is a no-op — don't zero shots
        self._start_seq = seq
        self.match_id = body.get("match_id")
        self.go_live_t = int(body.get("go_live_t", 0))
        self.shots = 0
        self.starts.append(body)
        if self.arm_state in ("lobby", "kitted", "armed"):
            self.arm_state = "armed"

    def _handle(self, env: dict) -> None:
        kind, body = env["kind"], env["body"]
        self.received.append(env)
        if kind == "ack":
            hi = int(body["seq_hi"])
            self.acks.append(hi)
            self.ring = [(s, e) for s, e in self.ring if s > hi]
        elif kind == "time_res":
            self.time_res.append(body)
            if not self._take_time_res(body) and self._recon is not None and self._burst_extra < 5:
                self._burst_extra += 1      # transport.js: a rejected reply is replaced (F477)
                self._send(self._time_req())
        elif kind == "assign":
            self.context["player"] = body.get("player")
            self.context["team"] = body.get("team")
            self.context["roster"] = body.get("roster")
            self.context["catalog"] = body.get("catalog")       # A10: what the phone browses
            self.context["policy"] = body.get("policy")
            self._absorb_context({"player": body.get("player")})
            self.arm_state = "kitted" if self.arm_state in ("idle", "connected") else self.arm_state
        elif kind == "loadout_ack":                              # A10 §4.2
            self.loadout_acks.append(body)
            print(f"loadout_ack {body.get('slot')} ok={body.get('ok')}" + (f" — {body['reason']}" if body.get("reason") else ""),
                  body.get("loadout"), flush=True)
        elif kind == "config":
            self.configs.append(body)
            self.context.update({k: body.get(k) for k in ("config", "frames", "roster")})
            self._absorb_context({"config": body.get("config"), "frames": body.get("frames")})
            # engine.js `_applyConfig` keeps an ARMED or LIVE phase. A hot joiner takes its `start` in the
            # welcome and its `config` after it, so resetting to LOBBY here stranded it there for the
            # whole match (the repeat `start` is a same-seq no-op). Found by chaos testing, 2026-09-24.
            if self.arm_state not in ("armed", "live"):
                self.arm_state = "lobby"
            ack = {"config_id": (body.get("config") or {}).get("config_id"), "ok": True}
            if self.no_config:
                ack = {"config_id": ack["config_id"], "ok": False, "err": "no_config"}
            elif self.gun_echo:
                # A36: a real gun answers the head's `$WEAP,0` with a slot-0 `$ALCD` carrying that
                # weapon's magazine. Fall back to the configured `gun_echo` only when the head has no
                # readable `$WEAP,0` (a stub compiler) -- never invent numbers.
                ack["gun_echo"] = (f"$ALCD,{self.spawn_ammo[0]},100,0,{self.spawn_ammo[1]},0,*"
                                   if self.spawn_ammo else self.gun_echo)
            else:
                ack = {"config_id": ack["config_id"], "ok": False, "err": "no_echo"}
            self._send(E.make_envelope("ack_config", ack))
        elif kind == "tutorial":
            self.tutorials.append(body)
        elif kind == "start":
            self._apply_start(body)
        elif kind == "feedback":
            self.feedback.append(body)
        elif kind == "control":
            self.controls.append(body)
            cmd = body.get("cmd")
            if cmd == "clock_resync" and self.ignore_resync:
                pass     # a phone whose re-sync is lost (chaos `clock_blind`): the step stays
            elif cmd == "clock_resync":
                # F474: the phone's `_clockResync`: a fresh burst of five time_req. Each time_res replaces the offset.
                self._forced, self._burst_best, self._recon = 5, None, None     # clock.js `restart()`
                for _ in range(5):
                    self._send(self._time_req())
            elif cmd in ("end", "recall", "panic"):
                self.arm_state = "kitted"
                self.alive = False
            elif (cmd in ("resync", "respawn", "relink") and body.get("match_id") == self.match_id
                  and body.get("player_id") == self.player_id):
                # A47: the demo phone's operator actions (engine.js `_operator`), answered with the
                # `operator_result` fact MC writes the feed line from.
                if cmd != "relink" and self.arm_state != "live":
                    self.emit({"type": "operator_result", "cmd": cmd, "ok": False, "why": "not live"})
                else:
                    if cmd == "respawn":
                        self.alive = True
                        self.emit({"type": "respawn", "operator": True})
                    self.emit({"type": "operator_result", "cmd": cmd, "ok": True})
            elif cmd == "abort_start" and self.arm_state == "armed":
                self.arm_state = "lobby"
                self.go_live_t = None
        elif kind == "apply":
            # Mirror the engine gate (A6.4 + A9.1 + A91): a runtime apply is written only when LIVE; a preview
            # apply fires only before the match (never ARMED or LIVE) and ONLY if every frame is $PLAY/$SFLASH/$VOL —
            # it can't smuggle state writes. Anything else is dropped, so a test can't go green on frames real
            # hardware ignores.
            frames = body.get("frames", [])
            if body.get("preview"):
                ok = self.arm_state in ("connected", "kitted", "lobby") and bool(frames) and all(
                    f.startswith(("$PLAY", "$SFLASH", "$VOL,")) for f in frames)
            else:
                ok = self.arm_state == "live"
            if ok:
                self.applies.append(body)
                log.info("apply %d frame(s) (%s)", len(frames), body.get("reason", ""))
            else:
                log.info("apply dropped (arm_state=%s, preview=%s)", self.arm_state, body.get("preview"))
        elif kind == "pull_log":
            self._send(E.make_envelope("log_data", {"node_id": self.node_id, "seq": 0,
                                                    "chunk": "mock log\n", "last": True}))

    async def _heartbeat(self) -> None:
        while True:
            if not self._paused:                       # a paused (asleep / out-of-range) phone sends nothing
                # The phone stamps every envelope with its SYNCED clock (transport.js `_sendKind`); MC reads the drift.
                self.send_status()
            await asyncio.sleep(self.heartbeat_ms / 1000.0)

    def _start_reconnect_burst(self) -> None:
        """clock.js `newBurst`: the first five samples of a clock REPLACE its offset (the sample count carries over a
        reconnect, so a part-synced node owes only the rest); a synced clock stays on the EWMA, but snaps to the
        burst's best sample if that differs from the pre-burst offset by more than CLOCK_STEP_MS (F477). A pending
        forced burst (`_forced`) is untouched, as in clock.js. The welcome seed is not a sample."""
        self._burst_best = None
        self._burst_extra = 0
        if self._samples >= 5:
            self._samples = 5
            self._recon = {"n": 5, "base": None, "best": None}
        else:
            self._recon = None

    def _take_time_res(self, body: dict) -> bool:
        """One round trip, as `clock.js sample()` takes it: a burst sample keeps the smallest-rtt offset and REPLACES the
        offset; any later sample moves it by an EWMA with alpha 0.2. A sample with rtt over 3x the running median is
        dropped (returns False). A phone that is `ignore_resync` (chaos `clock_blind`) takes no sample at all."""
        if self.ignore_resync:
            return True
        t_node = body["t_node"]
        rtt = time.time() * 1000 - t_node
        if rtt < 0:
            return False
        off = body["server_t"] - (t_node + rtt / 2)
        if len(self._rtts) >= 3:
            srt = sorted(self._rtts); m = len(srt) // 2
            med = srt[m] if len(srt) % 2 else (srt[m - 1] + srt[m]) / 2      # clock.js `_median`: an even count averages the middle two
            if rtt > 3 * med:
                return False
        self._rtts = (self._rtts + [rtt])[-32:]
        self._samples += 1
        bursting = self._forced > 0 or self._samples <= 5
        if self._forced > 0:
            self._forced -= 1
        if bursting:
            if self._burst_best is None or rtt < self._burst_best[0]:
                self._burst_best = (rtt, off)
            self.offset_ms = self._burst_best[1]
        else:
            r = self._recon
            if r is not None:
                if r["base"] is None:
                    r["base"] = self.offset_ms
                if r["best"] is None or rtt < r["best"][0]:
                    r["best"] = (rtt, off)
            self.offset_ms += 0.2 * (off - self.offset_ms)
            if r is not None:
                r["n"] -= 1
                if r["n"] <= 0:
                    self._recon = None
                    if abs(r["best"][1] - r["base"]) > CLOCK_STEP_MS:
                        self.offset_ms = r["best"][1]
        self.synced = True
        return True

    def _time_req(self) -> dict:
        return E.make_envelope("time_req", {"t_node": int(time.time() * 1000)}, t=self.synced_now())

    async def _periodic_sync(self) -> None:
        while True:
            await asyncio.sleep(self.sync_ms / 1000.0)
            if not self._paused:
                self._send(self._time_req())

    async def _engine_tick(self) -> None:
        while True:
            now = self.synced_now()
            if self.arm_state == "armed" and self.go_live_t and now >= self.go_live_t:
                self.arm_state = "live"
                self.alive = True
                self.hp, self.armor, self.ammo = self.max_hp, self.max_armor, 36
            elif (self.arm_state == "live" and self.go_live_t and self.time_limit_s
                  and now >= self.go_live_t + self.time_limit_s * 1000):
                self.arm_state = "kitted"
                self.alive = False
            await asyncio.sleep(0.1)



class UtilityNode:
    """A utility station on MC's node socket: `app/src/utility.js` `connectMc` + `utilityStatusBody`.

    It says hello as `node_type: "utility"` (no gun), sends the real utility heartbeat (`role: "utility"`, what the
    station is and whether it is armed) every second, and applies a `station_config` push the way the phone does: its
    kind, team, id and `armed` follow MC's arming. `report` holds the heartbeat fields a test may change. MockNode with
    `node_type="utility"` is NOT this: it sends a phone-shaped status (hp, ammo) with no `role`."""

    def __init__(self, url: str, node_id: str | None = None, platform: str = "android", *, heartbeat_s: float = 1.0):
        self.url, self.platform = url, platform
        self.node_id = node_id or f"util-{uuid.uuid4().hex[:6]}"
        self.heartbeat_s = heartbeat_s
        self.report: dict[str, Any] = {
            "kind": "respawn", "team": 255, "station_id": 0, "threshold": -70 if platform != "esp32" else -57,
            "live": False, "revives": 0, "armed": False, "battery": 80, "uptime_s": 1, "boot_count": 1}
        self.configs: list[dict] = []
        self.welcomed = asyncio.Event()
        self._ws = None
        self._task: asyncio.Task | None = None
        self._sending: set[asyncio.Task] = set()
        self.send_errors: list[Exception] = []

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"utility-node-{self.node_id}")

    async def wait_connected(self, timeout: float = 5.0) -> None:
        await asyncio.wait_for(self.welcomed.wait(), timeout)

    def status_body(self) -> dict:
        from .fakes import fake_app_ver
        return {"node_id": self.node_id, "arm_state": "connected", "synced": False, "role": "utility",   # station_link.h: always "connected"
                "app_ver": fake_app_ver(), "platform": self.platform, **self.report}

    def send_status(self) -> bool:
        """One heartbeat now (a harness change must not wait for the next beat). False when there is no open socket.
        A send that fails later is kept in `send_errors` and `flush()` raises it, so a harness never prints `ok`
        for a status that went nowhere."""
        if self._ws is None or not self.welcomed.is_set():
            return False
        ws = self._ws
        text = E.encode(E.make_envelope("status", self.status_body()))

        async def _go():
            try:
                await ws.send(text)
            except Exception as e:  # noqa: BLE001 - reported by flush()
                self.send_errors.append(e)
        task = asyncio.create_task(_go())
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)
        return True

    async def flush(self) -> None:
        """Wait for every queued heartbeat; raise if one failed to send (the socket closed under it)."""
        while self._sending:
            await asyncio.gather(*list(self._sending), return_exceptions=True)
        if self.send_errors:
            err, self.send_errors = self.send_errors[0], []
            raise RuntimeError(f"the status went nowhere: {err!r}")

    async def _run(self) -> None:
        from websockets.asyncio.client import connect
        from .fakes import fake_app_ver
        async with connect(self.url, ping_interval=None, max_size=E.MAX_ENVELOPE_BYTES + 1024, compression=None) as ws:
            await ws.send(E.encode(E.make_envelope("hello", {
                "node_id": self.node_id, "node_type": "utility", "app_ver": fake_app_ver(),
                "platform": self.platform, "seq_next": 1})))
            env = E.decode(await asyncio.wait_for(ws.recv(), 5), direction="mc")
            if env["kind"] != "welcome":
                raise RuntimeError(f"expected welcome, got {env['kind']}")
            self._ws = ws
            self.welcomed.set()

            async def beat():
                while True:
                    self.report["uptime_s"] = self.report.get("uptime_s", 0) + 1
                    self.send_status()
                    await asyncio.sleep(self.heartbeat_s)
            hb = asyncio.create_task(beat())
            try:
                async for raw in ws:
                    env = E.decode(raw, direction="mc")
                    if env["kind"] == "station_config":
                        self.apply_station_config(env["body"])
                        self.send_status()
            finally:
                hb.cancel()
                self._ws = None          # the socket is gone: send_status() must say so
                self.welcomed.clear()

    def apply_station_config(self, b: dict) -> None:
        self.configs.append(b)
        self.report.update(kind=b.get("kind"), team=b.get("team"), station_id=b.get("id"), armed=True, live=True)
        if b.get("threshold"):
            self.report["threshold"] = b["threshold"]

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task


# ---------------- CLI demo ----------------
async def _repl(node: MockNode) -> None:
    print("commands: hit <num> <team> [dmg] | die <num> <team> | respawn | fire [n] | drop | up | "
          "status | ready | pick <primary|secondary|perk> <weapon_id|perk_id|none> [try] | browse [off] | quit")
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        parts = line.split()
        if not parts:
            continue
        cmd, args = parts[0], parts[1:]
        try:
            if cmd == "hit":
                node.take_hit(int(args[0]), int(args[1]), int(args[2]) if len(args) > 2 else 9)
            elif cmd == "die":
                if not node.alive:
                    print("err: not alive, `die` would send nothing")   # F489: never a silent ok
                    continue
                node.die(int(args[0]), int(args[1]))
            elif cmd == "respawn":
                node.respawn()
            elif cmd == "fire":
                node.fire(int(args[0]) if args else 1)
            elif cmd == "drop":
                await node.disconnect()
            elif cmd == "up":
                node.reconnect()
            elif cmd == "ready":
                node.send_ready(True)
            elif cmd == "pick":                                  # A10: pick secondary body_armor / pick primary smg try
                slot, rid = args[0], args[1]
                cat = node.context.get("catalog") or {}
                kind = "none" if rid == "none" else ("perk" if any(p.get("perk_id") == rid for p in cat.get("perks") or []) else "weapon")
                node.send_loadout_request(slot, kind, None if kind == "none" else rid, try_=(len(args) > 2 and args[2] == "try"))
            elif cmd == "browse":
                node.send_loadout_browse(not (args and args[0] == "off"))
            elif cmd == "status":
                print(node.status_body(), "connected" if node.connected else "offline",
                      "ring", len(node.ring))
            elif cmd == "quit":
                break
            else:
                print("?")
        except (IndexError, ValueError) as e:
            print("bad args:", e)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Open BRX mock phone node")
    ap.add_argument("url", help="ws://host:port/ws (MC join URL / QR)")
    ap.add_argument("--gun", default="GUN-A")
    ap.add_argument("--tail", default="3D4F")
    ap.add_argument("--node-id", default=None)
    ap.add_argument("--no-echo", action="store_true", help="simulate a headset-less gun")
    ap.add_argument("--no-config", action="store_true",
                    help="F549: ack every push no_config, as the phone does when the gun loaded nothing (a broken head)")
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.v else logging.INFO,
                        format="%(asctime)s %(name)s %(message)s")

    async def _main():
        node = MockNode(args.url, node_id=args.node_id, gun_name=args.gun, gun_tail=args.tail,
                        gun_echo=None if args.no_echo else "$LCD,0,0,0,0,0,0,*", no_config=args.no_config)
        await node.start()
        try:
            await node.wait_connected(10)
            print(f"node {node.node_id} connected as {args.gun}-{args.tail}; session {node.session_id}")
        except asyncio.TimeoutError:
            print("not connected yet — will keep retrying in the background")
        await _repl(node)
        await node.close()

    asyncio.run(_main())


if __name__ == "__main__":
    main()
