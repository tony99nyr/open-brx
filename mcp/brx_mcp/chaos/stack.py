"""The real MC stack in one process, for chaos testing and the e2e scenario tests.

`Stack` is the REAL Session + NetServer + Compiler on an ephemeral port, driven by real MockNodes
over a real WebSocket. It moved here from `tests/e2e_util.py` (which re-exports it) so the chaos CLI
can use it outside the test runner.

`ChaosStack` adds what a chaos run needs on top: a real session store (so an MC restart can rebuild
the scorer from the stored facts), a session snapshot file, an MC clock offset (so a run can reach a
time limit without waiting for it), and `restart_mc()`, which replaces the Session and the NetServer
the way a new MC process does.

Needs `websockets`. Import it only after checking (see `tests/e2e_util.py`).
"""
from __future__ import annotations

import asyncio
import json

from ..storage import atomic_write_text
import pathlib
import secrets
import time

from ..mc.compile import Compiler
from ..mc.fakes import FakeArmory as _ProtocolFakeArmory
from ..mc.mock_node import MockNode
from ..mc.mcid import TrustRegistry
from ..mc.net import NetServer
from ..mc.tunnel import Tunnel
from ..mc.pieces import PieceStore
from ..mc.favourites import FavouriteStore
from ..mc.state import Session
from ..mc.store import Store

# A healthy configured-gun echo (headset proven); None = headset off / gun asleep.
GUN_ECHO = "$LCD,45,70,0,0,36,216,*"


async def until(pred, timeout=6.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(step)
    return pred()


async def push_when_ready(session, timeout=6.0, step=0.05) -> None:
    """Push the config once MC's readiness allows it. After an MC restart the phones re-sync their clocks, and MC
    refuses the push until they have (CLOCK NOT SYNCED); an operator waits, so the harness waits, bounded. Any other
    refusal, or one that outlasts the timeout, is raised as before."""
    end = time.monotonic() + timeout
    while True:
        try:
            session.push_config()
            return
        except ValueError as e:
            if "readiness blocks the push" not in str(e) or time.monotonic() >= end:
                raise
            await asyncio.sleep(step)


class FakeArmory(_ProtocolFakeArmory):
    """No enrolled guns: nodes self-identify, and binding is by gun_id == gun_name (state._find_player_for_gun)."""
    pass


class FileArmory(FakeArmory):
    """A per-run inventory with the real serial, sticker and BLE-tail binding shape."""

    def __init__(self, path: pathlib.Path):
        super().__init__()
        self.path = path
        self.last_read_ok = True

    def list(self):
        try:
            rows = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.last_read_ok = False
            return []
        self.last_read_ok = True
        return rows

    def bind_player(self, gun_id: str, player_id: str) -> None:
        if gun_id not in {record["gun_id"] for record in self.list()}:
            raise KeyError(f"unknown gun {gun_id}")


_FakeArmory = FakeArmory     # the old private name, still imported by some tests


class Stack:
    """Real Session + NetServer + Compiler on an ephemeral port. `async with Stack() as s: ...`."""

    node_cls: type = MockNode

    def __init__(self, mode: str = "tdm", time_limit_s: int = 30, **cfg):
        self.net = self._make_net()
        self.session = self._make_session(self.net)
        self._mode = mode
        self._time_limit_s = time_limit_s
        self._cfg = cfg
        self.nodes: list = []

    def _make_net(self) -> NetServer:
        return NetServer()

    def _make_session(self, net) -> Session:
        return Session(Compiler(), net, FakeArmory())

    async def __aenter__(self):
        await self.net.start("127.0.0.1", 0, "/ws", advertise_host="127.0.0.1")
        self.url = self.net.join_info()["url"]
        patch = {"mode": self._mode, "time_limit_s": self._time_limit_s}
        patch.update(self._cfg)
        self.session.set_config(patch)
        # F402 (2026-09-25): koth refuses push/start with nothing on the field that IS the hill, and
        # `force` does not open it. Chaos already models the whole station layer as a proxy rather than
        # a real utility hello (`actions.py _pick_possession_station`'s own comment: a bound player node
        # stands in for a Stick, faithfully, for the merge/reconnect/contested behaviour under test) --
        # this does the same for the ITEMS assignment `_koth_hill_fault` looks for, direct on the
        # Session the way `net.py _on_hello` would populate it for a real one.
        mode = self.session.config.get("mode")
        if (mode in ("koth", "domination") and self.session.config.get("station_source") == "phone"
                and not getattr(self, "real_stations", False)):
            # Domination plays on three hills (domination-design.md §2.4), KOTH on one
            for nid in (("chaos-hill", "chaos-hill-b", "chaos-hill-c") if mode == "domination" else ("chaos-hill",)):
                self.session.nodes.setdefault(nid, {"node_type": "utility"})
                self.session.set_station(nid, {"kind": "control"})
        return self

    async def __aexit__(self, *a):
        for n in self.nodes:
            await n.close()
        await self.net.stop()

    # -- driving helpers ---------------------------------------------------
    def add_player(self, display: str, gun: str, team_id: str | None = None, **kw):
        return self.session.add_player(display, team_id=team_id, gun_id=gun, **kw)

    async def connect_node(self, gun: str, *, gun_echo: str | None = GUN_ECHO,
                           node_id: str | None = None, heartbeat_ms: int = 40, **kw) -> MockNode:
        node = self.node_cls(self.url, node_id=node_id, gun_name=gun, gun_tail=gun.rsplit("-", 1)[-1],
                             gun_echo=gun_echo, heartbeat_ms=heartbeat_ms, backoff_cap_s=0.2, **kw)
        self.nodes.append(node)
        await node.start()
        await node.wait_connected()
        return node

    async def wait_ready(self, timeout=6.0) -> bool:
        """Every node bound + synced + a green readiness row → go."""
        return await until(lambda: self.session.readiness()["go"], timeout=timeout)

    async def push_and_start(self, runway_s: int = 1):
        await push_when_ready(self.session)
        assert await until(self.session.all_acked, 6.0), "not all nodes acked the config"
        info = self.session.start(runway_s=runway_s)
        return info

    async def wait_live(self, timeout=6.0) -> bool:
        return await until(lambda: all(n.arm_state == "live" and n.alive for n in self.nodes), timeout=timeout)


class ChaosNet(NetServer):
    """brx-chaos-10p: every chaos socket comes from 127.0.0.1, and with a tunnel up `NetServer.through_backhaul` reads
    every loopback socket as the tunnel (cloudflared dials MC on loopback). On a field the LAN phones have private
    addresses. Here a socket is the tunnel when it carries cloudflared's `Cf-Connecting-Ip` header, and the field LAN
    otherwise. With no tunnel this is the same answer the base class gives a loopback socket: LAN."""

    def through_backhaul(self, ws) -> bool:
        return self._gate_armed() and self._has_cf_header(ws)

    def advertise_mdns(self, expect_gen: int | None = None) -> bool:
        """Never publish a real `_openbrx._tcp` advert from a test run (a phone on the dev box's Wi-Fi would autojoin a
        dead address). `readvertise` still moves the host and runs its abort and generation logic."""
        return False


CHAOS_PUBLIC_URL = "wss://chaos-backhaul.invalid/ws"


class ChaosStack(Stack):
    """A `Stack` with a store, a snapshot file, an MC clock offset and an MC restart.

    `workdir` must be a folder that belongs to this run only (parallel safety): the store files and
    `session.json` go there."""

    def __init__(self, mode: str, time_limit_s: int, workdir: pathlib.Path, *,
                 real_armory: bool = False, real_stations: bool = False, node_count: int = 0, **cfg):
        self.workdir = pathlib.Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.armory_path = self.workdir / "armory.json"
        self.real_armory = real_armory
        self.real_stations = real_stations
        if real_armory:
            rows = [{"gun_id": f"SN-{i:02d}", "sticker": f"CHAOS-{i:02d}",
                     "ble": {"tail": f"C{i:03d}"}, "headset_pin": f"SN-{i:02d}",
                     "gen": "gen2_3", "fw": "v4.32", "labeled": True}
                    for i in range(node_count + 4)]
            atomic_write_text(self.armory_path, json.dumps(rows))
        self.backhaul = bool(cfg.pop("backhaul", False))   # a manual tunnel: the join gate is armed (A28.2)
        # A60: with `trust`, the install identity (the secret and the enrolled list) lives in `mcid-<n>/` under the run's
        # folder, so a restart keeps it, as `~/.brx-mcp` does, and `new_identity()` moves to a new folder (F697: a Mac
        # with no secret file makes a NEW MC IDENTITY at start). Without it, one in-memory secret serves every process.
        self.trust = bool(cfg.pop("trust", False))
        self._memory_secret = secrets.token_bytes(32)
        self.identities = 1
        self.moved_url: str | None = None      # `lan_move`'s join URL: the address MC hands out after a move
        self.mc_skew_ms = 0          # added to MC's clock only; the nodes keep real time
        self.generation = 0          # how many MC processes this run has had (0 = the first)
        self.sessions: list[Session] = []
        super().__init__(mode, time_limit_s, **cfg)

    def _make_net(self) -> NetServer:
        net = ChaosNet()
        net.trust = (TrustRegistry(self.workdir / f"mcid-{self.identities}") if self.trust
                     else TrustRegistry(None, install_secret=self._memory_secret))
        return net

    @property
    def install_secret(self) -> bytes:
        return self.net.trust.secret

    def mc_now(self) -> int:
        return int(time.time() * 1000) + self.mc_skew_ms

    def _make_session(self, net) -> Session:
        store = Store(f"chaos{self.generation}", self.workdir / f"store-{self.generation}.sqlite")
        armory = FileArmory(self.armory_path) if self.real_armory else FakeArmory()
        s = Session(Compiler(), net, armory, store=store, now_ms=self.mc_now,
                    mono_ms=lambda: int(time.monotonic() * 1000))   # F474: the monotonic clock, so mc_clock_step registers
        s._persist_path = self.workdir / "session.json"
        self.sessions.append(s)
        return s

    def _attach_operator_shelves(self) -> None:
        # The live launcher attaches these after restore/resume, from files outside session.json.
        self.session.attach_pieces(PieceStore(self.workdir / "pieces.json", now_ms=self.session.now_ms))
        self.session.favourites = FavouriteStore(self.workdir / "favourites.json", now_ms=self.session.now_ms)

    async def __aenter__(self):
        await super().__aenter__()
        self._attach_operator_shelves()
        self._attach_tunnel()
        return self

    def _attach_tunnel(self) -> None:
        if self.backhaul:
            self.session.attach_tunnel(Tunnel(public_url=CHAOS_PUBLIC_URL, which=lambda _b: None))

    def new_identity(self) -> None:
        """The next MC process makes a NEW identity (F697): every trust key a phone holds stops proving it."""
        self.identities += 1

    def snapshot_now(self) -> None:
        """Write session.json now, past the 2 s debounce (what a process writes on its last change)."""
        self.session._persist_last = 0.0
        self.session._persist_dirty = True
        self.session._persist()

    async def restart_mc(self, *, crash: bool = False, on_session=None) -> str | None:
        """Stop this MC (socket server down, every node link drops) and start a new one from the snapshot.

        Mirrors `__main__`: a new NetServer, a new store FILE, `restore_snapshot()`, then
        `resume_match()` once the store is attached. The nodes keep running and reconnect to the new
        URL on their own backoff. Returns the phase the new MC resumed into (None = nothing resumed).

        `crash=False` is a clean stop: the last snapshot write is flushed past its 2 s debounce, as
        `atexit` does. `crash=True` skips that flush, so the new MC reads whatever the old one last wrote.
        `on_session(session)` runs on the new Session before it resumes (to hook it)."""
        if not crash:
            self.snapshot_now()
        old_net, old_session = self.net, self.session
        await old_net.stop()
        if old_session.store is not None:
            old_session.store.close()
        self.generation += 1
        self.net = self._make_net()
        self.session = self._make_session(self.net)
        if on_session is not None:
            on_session(self.session)
        self.session.restore_snapshot()
        phase = self.session.resume_match()
        self._attach_operator_shelves()
        self._attach_tunnel()
        await self.net.start("127.0.0.1", 0, "/ws", advertise_host="127.0.0.1")
        self.url = self.net.join_info()["url"]
        if self.moved_url is not None:
            # F697: a real MC comes back on the address the laptop has NOW and its fixed port, so the QR it hands out
            # is the one from before the restart. The test socket's port is new each time: hand out the old URL.
            self.net.move_host(self.moved_url.split("//", 1)[1].rsplit(":", 1)[0])
            self.session.set_ws_url(self.moved_url)
        for n in self.nodes:
            n.url = self.url
        return phase

    async def __aexit__(self, *a):
        await super().__aexit__(*a)
        for s in self.sessions:
            if s.store is not None:
                s.store.close()
