"""M-NET server — the node↔MC WebSocket (docs/spec/contracts.md §5/§5a/§5b/§7/§9; the retired net.md is docs/archive/spec-net.md).

`NetServer` is an asyncio component the M-MC core composes: it moves envelopes and enforces the
wire rules (version gate, validation, size cap, per-node seq dedup + ack, status path with
t_recv, staleness, takeover, rogue quarantine, time service) and never interprets an Event body.

    net = NetServer()
    net.hydrate(lambda hello: core.welcome_node_for(hello))   # MC answers by gun first, node_id second
    net.on_event(core.ingest)      # (node_id, ev, t_recv)  — post-dedup persisted facts only
    net.on_status(core.status)     # (node_id, body, t_recv) — live-only heartbeat, latest wins
    await net.start("0.0.0.0", 8765)
    net.push(node_id, "config", {...}); net.broadcast("start", {...})

Requires `websockets>=13` (asyncio API). Import of this module does not require it; `start()` does.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import threading
import time
import secrets
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import envelope as E
from . import fieldwifi
from .mcid import TrustRegistry, valid_challenge
from .seen_nodes import SeenNodes
from .types import PROTOCOL_V, STALE_AFTER_MS, STATUS_HEARTBEAT_MS

log = logging.getLogger("brx.mc.net")

HELLO_TIMEOUT_S = 5.0          # net.md §8: no valid hello within the grace window → close
REORDER_WINDOW = 256           # net.md §4: small recent-set to tolerate reordering
ACTION_ID_WINDOW = 32          # F453: recent station_action envelope ids per node (a Stick queues at most 8)
HOLE_LIMIT = 400              # F513: seqs past an unfilled hole before MC gives up on it; under the phone ring's 500
HOLE_REFUSALS = 2             # F513: a hole refused this many times is permanent (the phone resends the same bytes)
# F513 (brx5's landed-late review): a phone resends its ring only after a reconnect, so a hole it has not resent within two
# heartbeats while its socket stays up is given up; until then every later fact stays un-acked and MC is not confident.
HOLE_GRACE_S = 2 * STATUS_HEARTBEAT_MS / 1000.0
PRUNE_AFTER_MS = 600_000          # unbound + disconnected + silent this long → record dropped

WS_PING_INTERVAL_S = STATUS_HEARTBEAT_MS / 1000.0   # server-initiated ping at the heartbeat cadence
WS_PING_TIMEOUT_S = STALE_AFTER_MS / 1000.0

_CLOSE_POLICY = 1008
_CLOSE_TAKEOVER = 4000
_CLOSE_VERSION = 4001
_CLOSE_INUSE = 4003     # A8: another live node holds this node_id/gun and the key did not match
_CLOSE_NO_SECRET = 4004  # A28.2: a hello through the TUNNEL without the session's join secret

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


# A28.2: where a FIELD node may legitimately dial MC from. Named explicitly rather than taken from
# `ipaddress.is_private`, which also counts the documentation ranges (192.0.2/24, 198.51.100/24,
# 203.0.113/24), 198.18/15 and 240/4 as private -- none of which is a LAN, and every one of which
# would have been waved past the secret. RFC1918 + RFC6598 (a tailnet) + link-local + ULA, and no more.
_PRIVATE_NETS: list = []


def _private_nets():
    global _PRIVATE_NETS
    if not _PRIVATE_NETS:
        import ipaddress
        _PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
            "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",   # RFC1918
            "100.64.0.0/10",                                    # RFC6598 / CGNAT -- a Tailscale tailnet
            "169.254.0.0/16", "fe80::/10",                      # link-local
            "fc00::/7",                                         # IPv6 ULA
        )]
    return _PRIVATE_NETS


def peer_class(host: str | None) -> str:
    """`"loopback"` | `"private"` | `"public"` | `"unknown"` for a peer address (A28.2).

    A PUBLIC peer is the one case where the join secret is required no matter what the tunnel is doing:
    a port forward or a Tailscale Funnel puts strangers straight onto the node socket with no
    `Cf-Connecting-Ip` header and no loopback hop to notice them by, which the first version of this
    gate missed entirely."""
    if not host:
        return "unknown"
    h = str(host)
    if h.lower().startswith("::ffff:"):      # the mapped-IPv4 prefix is hex and may arrive upper-cased
        h = h[7:]
    if h in _LOOPBACK:
        return "loopback"
    try:
        import ipaddress
        ip = ipaddress.ip_address(h)
    except ValueError:
        return "unknown"
    if ip.is_loopback:
        return "loopback"
    return "private" if any(ip in n for n in _private_nets() if ip.version == n.version) else "public"


def _peer_host(ws) -> str | None:
    peer = getattr(ws, "remote_address", None)
    return str(peer[0]) if isinstance(peer, (tuple, list)) and peer else None


def _request_headers(ws) -> list[tuple[str, str]]:
    """The upgrade request's headers, across websockets versions.

    `>=13` hangs them off `ws.request.headers`; older releases expose `ws.request_headers`. We read
    them for exactly one thing (`Cf-Connecting-Ip`, A28.2), so a version that offers neither simply
    falls back to the peer-address test rather than failing the connection."""
    h = getattr(getattr(ws, "request", None), "headers", None)
    if h is None:
        h = getattr(ws, "request_headers", None)
    if h is None:
        return []
    for getter in ("raw_items", "items"):
        fn = getattr(h, getter, None)
        if fn is not None:
            try:
                return [(str(k), str(v)) for k, v in fn()]
            except Exception:
                continue
    return []


def lan_ip() -> str:
    """Best-effort LAN address of this host (the UDP-connect trick; no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _key_eq(a: object, b: object) -> bool:
    """OP18: a node key or secret compared in constant time (the node socket can reach the internet through the tunnel).
    Never raises: two strings are compared as UTF-8 bytes (`compare_digest` refuses a non-ASCII str, Codex r1), None
    only equals None, and anything else (an int from a hostile hello) matches nothing, as a str key never equalled it."""
    if a is None or b is None:
        return a is None and b is None
    if not (isinstance(a, str) and isinstance(b, str)):
        return False
    return secrets.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


@dataclass
class NodeRecord:
    """Everything MC-side knows about one node_id. Survives disconnects (stale, not gone)."""

    node_id: str
    node_type: str = "phone"
    app_ver: str = ""
    gun_name: str | None = None
    gun_tail: str | None = None
    gun_fw: str | None = None
    player_id: str | None = None
    ws: Any = None                     # live ServerConnection or None
    hello_ok: bool = False
    last_seen: float = field(default_factory=time.monotonic)   # monotonic seconds
    stale: bool = False
    seq_hi: int = 0                    # highest persisted seq applied
    seq_reset: bool = False            # F474: its last hello said its seq counter started over (storage reset)
    node_key: str = ""                # A8: secret to re-claim this node_id / its gun
    via: str | None = None            # A28.3: the socket's path, STAMPED BY MC ("lan" | "backhaul")
    via_claimed: str | None = None    # what the node SAID (hello.via / status.reach) — diagnostics only
    displaced_keys: set = field(default_factory=set)   # keys of the (stale) holders this record displaced WITHOUT proving them
    applied: deque = field(default_factory=lambda: deque(maxlen=REORDER_WINDOW))
    # F513: seqs of event frames MC REFUSED. seq_hi is a maximum, so acking it after a refused fact told the phone to
    # drop that fact for good. While a hole is open the ack stops just below it; a stored resend closes it.
    holes: set = field(default_factory=set)
    hole_refusals: dict = field(default_factory=dict)   # seq -> times MC refused it
    hole_opened: dict = field(default_factory=dict)     # seq -> time.monotonic() the hole opened (HOLE_GRACE_S)
    lost_seqs: set = field(default_factory=set)        # holes given up: a later resend of one never reopens it
    lost_hi: int = 0                                   # the highest seq given up; the ack may run through it (seq_hi stays stored-only)
    malformed: E.MalformedCounter = field(default_factory=E.MalformedCounter)
    # F453: the envelope ids of the last station_action reports MC handled. A station resends a report until
    # `action_ack` names it, so a resend whose first copy did arrive is acked again and not applied twice.
    action_ids: deque = field(default_factory=lambda: deque(maxlen=ACTION_ID_WINDOW))

    @property
    def connected(self) -> bool:
        return self.ws is not None

    def view(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id, "node_type": self.node_type, "app_ver": self.app_ver,
            "gun_name": self.gun_name, "gun_tail": self.gun_tail, "gun_fw": self.gun_fw,
            "player_id": self.player_id, "connected": self.connected, "stale": self.stale,
            "last_seen_ms": int((time.monotonic() - self.last_seen) * 1000), "seq_hi": self.seq_hi,
            # A28.3: the live socket's path. Meaningless once the socket is gone, so a disconnected
            # record reports nothing rather than the path it used last.
            "reach": self.via if self.connected else None,
            "reach_claimed": self.via_claimed,
        }


def clean_server_name(name: object) -> str:
    """F659: the name phones show (`JOINED <name>`): the host name without a trailing `.local`, at most 32 characters."""
    n = "".join(c for c in str(name or "") if c.isprintable()).strip()
    if n.lower().endswith(".local"):
        n = n[:-6]
    return n[:32] or "MC"


class _Rejected(Exception):
    """Raised inside _on_hello when a takeover is refused (A8); the handler returns quietly."""


class NetServer:
    """Implements `interfaces.NetServer` (sync callback registration; async start/stop)."""

    def __init__(self, *, session_id: str | None = None, stale_after_ms: int = STALE_AFTER_MS,
                 hello_timeout_s: float = HELLO_TIMEOUT_S, ping_interval_s: float = WS_PING_INTERVAL_S,
                 trust: TrustRegistry | None = None):
        self.session_id = session_id or uuid.uuid4().hex[:8]
        # A60: MC's install identity. In memory unless the caller hands in a persisted one (`__main__`).
        self.trust = trust if trust is not None else TrustRegistry(None)
        self.field_wifi_path: Path | None = None   # demo/ephemeral builds inject their throwaway path
        # F659: two MCs on one LAN. Phones prefer the one they last joined, else the newer `started_at`.
        self.started_at = E.now_ms()
        self.server_name = clean_server_name(socket.gethostname())
        self.seen = SeenNodes(None)         # F659: swapped for the persistent list by __main__
        self.stale_after_ms = stale_after_ms
        self.hello_timeout_s = hello_timeout_s
        self.ping_interval_s = ping_interval_s
        self.nodes: dict[str, NodeRecord] = {}
        self.encode_failures: dict[str, int] = {}   # O14: downlink kind -> frames that failed to encode (not sent)
        # prior utility id -> HUD id while an authenticated F184 welcome is in flight. This keeps the
        # old proof retryable until the acknowledgement is actually delivered.
        self._utility_handoffs: dict[str, str] = {}
        self._hydrate: Callable[[dict], dict | None] | None = None
        self._retain: Callable[[str], bool] | None = None    # F492: node ids MC still holds (a station), never pruned
        self._resolve_gun: Callable[[str, str], str | None] | None = None   # (gun_name, gun_tail) -> player_id (A8 by gun)
        self._on_node: list[Callable[[dict], None]] = []
        self._on_event: list[Callable[[str, dict, int], None]] = []
        self._on_batch: list[Callable[[str, list, int], None]] = []
        self._on_status: list[Callable[[str, dict, int], None]] = []
        self._on_node_message: list[Callable[[str, str, dict, int], None]] = []
        self._on_clock: list[Callable[[str, int, int, str], None]] = []
        self._on_stale: list[Callable[[str, int], None]] = []
        self._on_return: list[Callable[[str], None]] = []
        self._on_disconnect: list[Callable[[str], None]] = []
        self._server = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stale_task: asyncio.Task | None = None
        self._host = "0.0.0.0"
        self._advertised_host: str | None = None
        self._port = 0
        self._ws_path = "/ws"
        self._zeroconf = None
        self.addr_watch: asyncio.Task | None = None   # F697: __main__'s LAN address watcher (`_follow_lan_address`)
        # `advertise_mdns()` runs in a worker thread behind a 6 s `wait_for` (see `__main__`), and a
        # timeout abandons the AWAIT, not the thread. These two guard the late finisher.
        self._mdns_lock = threading.Lock()
        self._mdns_abort = threading.Event()
        self._mdns_gen = 0                  # F697: bumped by each abort, so a thread from an older attempt never publishes
        # A28.2: the join body every `welcome` carries, and the secret the tunnel path is gated on.
        # Session owns all three values and pushes them down with `set_join()`.
        self.join_secret = ""
        self._pub: str | None = None
        self._armed: bool | Callable[[], bool] = False
        self.stats = {"malformed": 0, "quarantined": 0, "takeovers": 0, "replays": 0, "events": 0, "rejected": 0, "evicted": 0,
                      "dispatch_errors": 0}
        self._decode_bugs_logged: set[str] = set()                 # one log per decoder exception type
        self._dispatch_bugs_logged: set[tuple[str, object]] = set()   # one log per (node, kind); capped below

    # ---------------- registration (interfaces.NetServer) ----------------
    def hydrate(self, cb: Callable[[dict], dict | None]) -> None:
        self._hydrate = cb

    def retain(self, cb: Callable[[str], bool]) -> None:
        """F492: MC names the node ids it still holds (an assigned station), so an offline one keeps its record and its
        F184 handoff key past PRUNE_AFTER_MS."""
        self._retain = cb

    def _prunable(self, rec: NodeRecord, now: float) -> bool:
        """An unbound, disconnected record silent past PRUNE_AFTER_MS, which MC does not still hold (net.md §8)."""
        if not (rec.hello_ok and rec.ws is None and rec.player_id is None
                and int((now - rec.last_seen) * 1000) > PRUNE_AFTER_MS):
            return False
        return not (self._retain is not None and self._call(self._retain, rec.node_id) is True)

    def resolve_gun(self, cb: Callable[[str, str], str | None]) -> None:
        """A8: the SAME fuzzy gun→player resolution hydrate uses (case, base name, tail), so the holder check
        runs against the record actually bound to that player — not just an exact gun_name match."""
        self._resolve_gun = cb

    def on_node(self, cb: Callable[[dict], None]) -> None:
        self._on_node.append(cb)

    def on_event(self, cb: Callable[[str, dict, int], None]) -> None:
        self._on_event.append(cb)

    def on_batch(self, cb: Callable[[str, list, int], None]) -> None:
        """Fired once per event_batch with the post-dedup items (A5.7 re-base runs here)."""
        self._on_batch.append(cb)

    def on_status(self, cb: Callable[[str, dict, int], None]) -> None:
        self._on_status.append(cb)

    def on_clock(self, cb: Callable[[str, int, int, str], None]) -> None:
        """F474: (node_id, env.t, t_recv, kind) for every LIVE status and time_req. Never a batched or flushed fact."""
        self._on_clock.append(cb)

    def on_node_message(self, cb: Callable[[str, str, dict, int], None]) -> None:
        self._on_node_message.append(cb)

    def on_stale(self, cb: Callable[[str, int], None]) -> None:
        self._on_stale.append(cb)

    def on_return(self, cb: Callable[[str], None]) -> None:
        self._on_return.append(cb)

    def on_disconnect(self, cb: Callable[[str], None]) -> None:
        """The socket for this node_id just went away. Distinct from `on_stale`, which fires
        STALE_AFTER_MS later: a path (`reach`) stops being true the instant the socket does, and the
        snapshot is built from Session's own node dicts, which never see `NodeRecord.view()`."""
        self._on_disconnect.append(cb)

    # ---------------- lifecycle ----------------
    async def start(self, host: str = "0.0.0.0", port: int = 8765, ws_path: str = "/ws",
                    *, advertise_host: str | None = None) -> None:
        from websockets.asyncio.server import serve
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        self._loop = asyncio.get_running_loop()
        self._host, self._ws_path = host, ws_path
        self._advertised_host = advertise_host
        # a restarted server must be able to advertise again: `stop()` sets the abort latch, and
        # without this it was one-way — `resume_mdns()` had no caller at all, so the guard was only
        # half applied (review 2026-09-01)
        self.resume_mdns()

        def process_request(connection, request):
            if request.path != ws_path:
                return Response(404, "Not Found", Headers(), b"not found\n")
            return None

        self._server = await serve(
            self._handler, host, port,
            process_request=process_request,
            ping_interval=self.ping_interval_s, ping_timeout=WS_PING_TIMEOUT_S,
            max_size=E.MAX_ENVELOPE_BYTES + 1024,
            compression=None,
            close_timeout=1.0,   # a quarantined/taken-over peer with a backed-up inbox must not hold us for 10 s
        )
        self._port = self._server.sockets[0].getsockname()[1]
        self._stale_task = self._loop.create_task(self._stale_loop())
        log.info("M-NET listening on %s", self.join_info()["url"])

    async def stop(self) -> None:
        if self._stale_task:
            self._stale_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stale_task
            self._stale_task = None
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self.addr_watch is not None:
            self.addr_watch.cancel()
            self.addr_watch = None
        self.abort_mdns()               # a still-running advertise thread must not re-arm after stop
        with self._mdns_lock:
            zc, self._zeroconf = self._zeroconf, None
        if zc is not None:
            with contextlib.suppress(Exception):
                zc.close()

    @property
    def port(self) -> int:
        return self._port

    def join_info(self) -> dict[str, Any]:
        host = self._advertised_host
        if host is None:
            host = self._host if self._host not in ("", "0.0.0.0", "::") else lan_ip()
        url = f"ws://{host}:{self._port}{self._ws_path}"
        return {"url": url, "session_id": self.session_id, "qr": url}

    def on_field_wifi(self, ws) -> bool:
        """A93: is this peer on the field Wi-Fi, so it may get the field Wi-Fi password? Its IPv4 address must share the
        /24 of the address MC hands phones (the QR). A VPN or tailnet peer (private, so LAN for the join secret), an
        IPv6 peer and an unreadable one get nothing. A venue net wider than /24 then gets nothing either: the phone
        falls back to Android's Wi-Fi panel."""
        import ipaddress
        def v4(h: str | None):
            h = str(h or "")
            h = h[7:] if h.lower().startswith("::ffff:") else h
            try:
                ip = ipaddress.ip_address(h)
            except ValueError:
                return None
            return ip if ip.version == 4 and not ip.is_loopback else None
        peer = v4(_peer_host(ws))
        mine = v4(urlparse(self.join_info()["url"]).hostname)
        return bool(peer and mine and ipaddress.ip_network(f"{mine}/24", strict=False) == ipaddress.ip_network(f"{peer}/24", strict=False))

    # ---------------- A28.2 join (secret + public URL) ----------------
    def set_join(self, *, secret: str | None = None, pub: str | None = None,
                 armed: bool | Callable[[], bool] | None = None) -> None:
        """Session hands the net the current join body.

        `armed` is "is there a public path into this socket right now", and it may be a CALLABLE —
        Session passes one that reads `Tunnel.armed` live. It must not be a snapshot of the tunnel's
        `status`: status is what we last read off the child's stdout, and the gate has to stay up for as
        long as the child is routing, however little we can read from it."""
        if secret is not None:
            self.join_secret = str(secret)
        self._pub = pub or None
        if armed is not None:
            self._armed = armed

    def _gate_armed(self) -> bool:
        a = self._armed
        if callable(a):
            try:
                return bool(a())
            except Exception as e:
                # One line, not a traceback: this is a decision, not a crash, and the decision is to
                # fail CLOSED — ask for the secret rather than skip it.
                log.warning("join gate callback raised (%s: %s) — treating the tunnel as ARMED",
                            type(e).__name__, e)
                return True
        return bool(a)

    def join_body(self) -> dict[str, Any]:
        """`welcome.join`, and the body of the MC→node `join` push (A28.2)."""
        return {"pub": self._pub, "secret": self.join_secret}

    def _has_cf_header(self, ws) -> bool:
        return any(k.lower() == "cf-connecting-ip" for k, _v in _request_headers(ws))

    def _enrol_peer(self, ws) -> str | None:
        """The rate-limit key for an enrolment. Every tunnel phone reaches MC from cloudflared on loopback, so
        one address would put the whole remote field in one bucket. A loopback socket that came through the
        tunnel is keyed by its `Cf-Connecting-Ip` instead (Cloudflare sets that header; a LAN peer is never
        loopback). Any other socket is keyed by its address."""
        host = _peer_host(ws)
        if peer_class(host) == "loopback" and self.through_backhaul(ws):
            cf = next((v.strip() for k, v in _request_headers(ws) if k.lower() == "cf-connecting-ip" and v.strip()), None)
            if cf:
                return "cf:" + cf[:64]
        return host

    def through_backhaul(self, ws) -> bool:
        """Did this socket come in over a public path (A28.2/A28.3)? One predicate, two jobs: it decides
        whether the join secret is required AND it is what stamps `reach`, because those are the same
        question and MC must not answer them differently.

        * a PUBLIC peer is backhaul whatever the tunnel is doing — that is the port-forward /
          Tailscale-Funnel case, which carries no `Cf-Connecting-Ip` and never touches loopback;
        * loopback or a `Cf-Connecting-Ip` header counts only while the gate is ARMED, because
          cloudflared dials us on 127.0.0.1 — with no tunnel running, loopback is just a dev box.

        An UNKNOWN peer (no address off the transport) follows the gate. With no public path there is
        nothing to guard and it counts as LAN, because the mandatory floor is that a typed address works
        (§5) and locking the field out on a platform quirk is the worse match-day bug. With the gate
        ARMED there IS a public path, and a peer we cannot read is precisely the case not to wave
        through, so it is gated."""
        cls = peer_class(_peer_host(ws))
        if cls == "public":
            return True
        if not self._gate_armed():
            return False
        return cls in ("loopback", "unknown") or self._has_cf_header(ws)

    def _secret_ok(self, ws, body: dict) -> bool:
        if not self.join_secret:
            return True                     # no secret exists to check (a pre-A28 session)
        if not self.through_backhaul(ws):
            return True                     # A28.2: a LAN hello is never refused for lacking one
        return _key_eq(str(body.get("secret") or ""), self.join_secret)

    def advertise_mdns(self, expect_gen: int | None = None) -> bool:
        """Publish `_openbrx._tcp` via zeroconf if the package is available (net.md §3). Returns
        True if advertising. Optional — QR/manual entry are the mandatory paths."""
        try:
            from zeroconf import ServiceInfo, Zeroconf
        except ImportError:
            log.info("zeroconf not installed — mDNS advertising skipped")
            return False
        host = self.join_info()["url"].split("//")[1].split(":")[0]
        info = ServiceInfo(
            "_openbrx._tcp.local.", f"mc-{self.session_id}._openbrx._tcp.local.",
            addresses=[socket.inet_aton(host)], port=self._port,
            properties={"ver": str(PROTOCOL_V), "session_id": self.session_id, "ws_path": self._ws_path,
                        "started_at": str(self.started_at), "server_name": self.server_name},
            server=f"openbrx-{self.session_id}.local.",
        )
        with self._mdns_lock:
            gen = self._mdns_gen if expect_gen is None else expect_gen
        if self._mdns_abort.is_set() or self._mdns_gen != gen:
            return False
        zc = Zeroconf()
        zc.register_service(info)
        # We may have taken longer than the caller's 6 s cap, or MC may have stopped while we were
        # inside a wedged multicast stack. Either way the caller has already moved on: a service
        # advertised here would be one nothing owns and `stop()` has already run past, so phones
        # would keep discovering an MC that is gone (polish-loop deferred low).
        with self._mdns_lock:
            if self._mdns_abort.is_set() or self._mdns_gen != gen or self._server is None:   # F697: a newer attempt owns it, or MC stopped
                zc_late = zc
            else:
                self._zeroconf, zc_late = zc, None
        if zc_late is not None:
            log.info("mDNS registered after the caller gave up — unpublishing")
            with contextlib.suppress(Exception):
                zc_late.close()
            return False
        return True

    def move_host(self, host: str) -> None:
        """F697: hand out `host` from now on (`join_info`, so the QR). `readvertise` moves the mDNS advert too."""
        self._advertised_host = host

    def readvertise(self, host: str) -> bool:
        """F697 (field 2026-12-06): the Mac changed networks and MC kept handing out its start-up address, so the mDNS
        advert failed (`Can't assign requested address`) and the QR pointed at the old network. Hand out `host` from now
        on (`join_info`, so the QR) and publish the advert again on it. Blocking (zeroconf): run it in a worker thread,
        as `advertise_mdns`. False when the advert is not up (no zeroconf, a stopped server, a failed register); the
        address still moves."""
        self.move_host(host)
        mine = self.abort_mdns()            # ends any older attempt; `mine` ends when a later abort comes (a timeout, stop, a move)
        with self._mdns_lock:
            if self._mdns_gen != mine:
                return False                # a newer attempt owns the advert now: never close it
            zc, self._zeroconf = self._zeroconf, None
        if zc is not None:
            with contextlib.suppress(Exception):
                zc.close()
        if self._server is None:
            return False                    # stopped: `stop()` owns the latch, never re-arm it here
        with self._mdns_lock:
            if self._mdns_gen != mine:
                return False                # aborted while the old advert closed
            self._mdns_abort.clear()        # this attempt is the newest: let it publish
        try:
            return self.advertise_mdns(expect_gen=mine)
        except Exception as e:
            log.warning("mDNS re-advertise on %s failed (%s: %s): QR and typed join still work", host, type(e).__name__, e)
            return False

    def abort_mdns(self) -> int:
        """Give up on an in-flight `advertise_mdns()`: it unpublishes itself if it finishes late. Returns the new generation."""
        with self._mdns_lock:
            self._mdns_gen += 1
            gen = self._mdns_gen
        self._mdns_abort.set()
        return gen

    def resume_mdns(self) -> None:
        """Clear a previous abort so a fresh `advertise_mdns()` can succeed.

        Without this the flag is one-way: one 6 s timeout (or one `stop()`) would make every later
        attempt on this NetServer return False forever. Nothing retries today, but a one-way latch on
        a restartable server is a trap for whoever adds the retry (review 2026-09-01)."""
        self._mdns_abort.clear()

    # ---------------- downlink ----------------
    def push(self, node_id: str, kind: str, body: dict) -> bool:
        """Best-effort send to one node. Returns False if the node has no live socket."""
        rec = self.nodes.get(node_id)
        if rec is None or rec.ws is None:
            return False
        return self._send(rec, kind, body)

    def broadcast(self, kind: str, body: dict) -> int:
        n = 0
        for rec in list(self.nodes.values()):
            if rec.ws is not None:
                if self._send(rec, kind, body):
                    n += 1
        return n

    def _send(self, rec: NodeRecord, kind: str, body: dict) -> bool:
        """Encode and queue one frame. An envelope that cannot be encoded (O14: oversize) is logged with the
        node, the kind and the size, counted in `encode_failures`, and NOT sent: the caller gets False."""
        try:
            text = E.encode(E.make_envelope(kind, body))
        except E.EnvelopeError as e:
            self.encode_failures[kind] = self.encode_failures.get(kind, 0) + 1
            log.error("could not encode %s for node %s (%s: %s); not sent", kind, rec.node_id, e.reason, e.detail)
            return False
        ws = rec.ws
        if ws is None or self._loop is None:
            return False

        async def _go():
            try:
                await ws.send(text)
            except Exception as e:      # socket gone between check and send — best-effort
                log.debug("push %s to %s failed: %s", kind, rec.node_id, e)

        self._loop.create_task(_go())
        return True

    # ---------------- per-connection handler ----------------
    async def _handler(self, ws) -> None:
        peer = getattr(ws, "remote_address", None)
        rec: NodeRecord | None = None
        counter = E.MalformedCounter()
        try:
            # --- hello gate (net.md §8 rogue handling) ---
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.hello_timeout_s)
            except asyncio.TimeoutError:
                self.stats["quarantined"] += 1
                log.info("no hello from %s within %.1fs — closing", peer, self.hello_timeout_s)
                await ws.close(_CLOSE_POLICY, "no hello")
                return
            try:
                env = E.decode(raw)
            except E.EnvelopeError as e:
                self.stats["malformed"] += 1
                if e.reason == "version":
                    with contextlib.suppress(Exception):
                        await ws.send(E.encode(E.make_envelope("control", {"cmd": "end", "reason": "version"})))
                    await ws.close(_CLOSE_VERSION, "version")
                else:
                    await ws.close(_CLOSE_POLICY, f"bad hello: {e.reason}")
                return
            if env["kind"] != "hello":
                self.stats["quarantined"] += 1
                await ws.close(_CLOSE_POLICY, "first frame must be hello")
                return
            try:
                rec = await self._on_hello(ws, env)
            except _Rejected:
                return
            counter = rec.malformed

            # --- main loop ---
            async for raw in ws:
                t_recv = E.now_ms()
                try:
                    env = E.decode(raw)
                except Exception as e:
                    # Seams #1 belt (brx3): decode refuses with EnvelopeError; anything else is a decoder bug, and one
                    # bad frame must cost the frame, never the node's socket. Counted as malformed, logged loudly once.
                    if not isinstance(e, E.EnvelopeError) and type(e).__name__ not in self._decode_bugs_logged:
                        self._decode_bugs_logged.add(type(e).__name__)
                        log.exception("decoder raised %s on a frame from %s (counted as malformed)", type(e).__name__, rec.node_id)
                    self.stats["malformed"] += 1
                    salvaged = self._note_holes(rec, raw)
                    if salvaged is not None and rec.ws is ws:
                        # F513 (Codex r1): one bad item used to sink a whole resent batch (up to 200 good facts)
                        self._touch(rec)
                        with contextlib.suppress(Exception):
                            self._dispatch(rec, salvaged, t_recv)
                        continue
                    counter.hit()
                    log.debug("malformed from %s: %s", rec.node_id, e)
                    if counter.too_many():
                        self.stats["quarantined"] += 1
                        log.warning("quarantining %s: malformed flood", rec.node_id)
                        await ws.close(_CLOSE_POLICY, "malformed flood")
                        return
                    continue
                if rec.ws is not ws:      # taken over while we were waiting
                    return
                self._touch(rec)
                try:
                    self._dispatch(rec, env, t_recv)
                except Exception:
                    # A bug handling one frame used to fall to the handler's outer except and drop the socket; the
                    # phone reconnected and resent the same frame. Log each (node, kind) once, count, keep the socket.
                    self.stats["dispatch_errors"] += 1
                    key = (rec.node_id, env.get("kind"))
                    if key not in self._dispatch_bugs_logged and len(self._dispatch_bugs_logged) < 256:   # node ids are the client's
                        self._dispatch_bugs_logged.add(key)
                        log.exception("handling %s from %s failed (the socket stays open)", key[1], rec.node_id)
                    # An event may have advanced seq_hi before the failure: ack what MC holds, or the phone keeps that
                    # fact until a reconnect (the dropped socket used to force one, whose welcome carried seq_hi).
                    if env.get("kind") in ("event", "event_batch"):
                        with contextlib.suppress(Exception):
                            self._send(rec, "ack", {"seq_hi": self._ack_hi(rec)})
                    elif env.get("kind") in ("hello", "bind"):
                        # Opus r1: a half-applied hello or bind (the gun claimed, on_node never fired) would last the whole
                        # session; the socket drop forces the fresh hello and bind that repairs it, so keep it for these.
                        raise
        except Exception as e:            # websockets closes raise ConnectionClosed* subclasses
            name = type(e).__name__
            if not name.startswith("ConnectionClosed"):
                log.exception("handler error for %s", rec.node_id if rec else peer)
        finally:
            if rec is not None and rec.ws is ws:
                log.info("node %s disconnected (last seq %d)", rec.node_id, rec.seq_hi)
                self._drop_socket(rec)

    def _drop_socket(self, rec: NodeRecord):
        """THE one place a record loses its socket. Returns the socket so a caller can close it.

        Every path that used to write `rec.ws = None` by hand is routed here, because `reach` and the
        `on_disconnect` fan-out have to happen at all four of them, not just at the handler's `finally`.
        A takeover, an evict, a node_id switch and a refused bind end a socket just as surely as a
        dropped connection does -- and a coverage fix that covers only one of them is not a fix."""
        ws, rec.ws = rec.ws, None
        rec.via = None                     # A28.3: a dead socket has no path
        for cb in self._on_disconnect:
            self._call(cb, rec.node_id)
        return ws

    def _fresh(self, rec: NodeRecord, now: float | None = None) -> bool:
        """A8: a record that said hello and was heard from within STALE_AFTER_MS — connected or not."""
        return rec.hello_ok and ((now if now is not None else time.monotonic()) - rec.last_seen) * 1000 < self.stale_after_ms

    def _gun_holders(self, rec: NodeRecord, gun_name: str, gun_tail: str) -> list[NodeRecord]:
        """Records other than `rec` that currently hold this gun: an exact gun_name match, or the node bound to
        the player the gun RESOLVES to (the fuzzy match hydrate would use — lowercase, base name, tail)."""
        pid = None
        if self._resolve_gun is not None and (gun_name or gun_tail):
            try:
                pid = self._resolve_gun(gun_name, gun_tail)
            except Exception:
                log.exception("resolve_gun callback failed")
        out = []
        for other in self.nodes.values():
            if other is rec:
                continue
            if (gun_name and other.gun_name == gun_name) or (pid and other.player_id == pid):
                out.append(other)
        return out

    def _claim_gun(self, rec: NodeRecord, presented_key: str, gun_name: str, gun_tail: str, where: str) -> NodeRecord | None:
        """A8 gun rule shared by hello and bind. Returns the fresh holder that BLOCKS the claim (caller closes
        4003), or None when the claim may proceed — after displacing any stale / keyed holders' sockets."""
        # Only ever called from a hello/bind handler, i.e. after `start()` has set `_loop` — same invariant
        # `evict()` below checks explicitly; this asserts it instead of silently no-op'ing a takeover.
        assert self._loop is not None, "_claim_gun ran before the server's event loop was set"
        now = time.monotonic()
        for other in self._gun_holders(rec, gun_name, gun_tail):
            fresh = self._fresh(other, now)
            # A8.2: only the holder's own key proves a claim against a FRESH holder. A keyless hello may still displace a
            # STALE holder (hot-swap of a dead phone). The displaced owner's key is remembered on the displacer so that
            # when the owner comes back WITH its key it wins over a displacer that has itself gone stale — and records
            # nothing (else the displacer could use its own key to take the gun straight back). A FRESH displacer keeps
            # the gun even against the returning keyed owner: the hot-swap phone is the one mounted on the player; a dead
            # phone that reboots in a pocket must not yank the binding mid-match (operator EVICT if that is wrong).
            proven = _key_eq(presented_key, other.node_key)
            returning = bool(presented_key) and any(_key_eq(presented_key, k) for k in other.displaced_keys)
            if fresh and not proven:
                self.stats["rejected"] += 1
                log.warning("%s for gun %s refused — node %s holds it (fresh, key not proven)", where, gun_name or gun_tail, other.node_id)
                return other
            if not (proven or returning):
                rec.displaced_keys.add(other.node_key)
                rec.displaced_keys |= other.displaced_keys
                rec.displaced_keys.discard(rec.node_key)
            if other.ws is None:
                continue                      # stale (or keyed) and already disconnected: nothing to displace
            self.stats["takeovers"] += 1
            log.warning("gun %s re-bound at %s from %s node %s to %s", gun_name or gun_tail, where, "keyed" if fresh else "stale", other.node_id, rec.node_id)
            old = self._drop_socket(other)
            self._loop.create_task(self._close_quiet(old, _CLOSE_TAKEOVER, "gun taken over"))
        return None

    def evict(self, node_id: str) -> bool:
        """Operator recovery (host UI): drop a node NOW — close its socket (4000), forget its gun/player, rotate its key
        and mark it stale so whatever it squatted on can be claimed by the next hello. Returns False for an unknown id."""
        rec = self.nodes.get(node_id)
        if rec is None:
            return False
        ws = self._drop_socket(rec)
        if ws is not None and self._loop is not None:
            self._loop.create_task(self._close_quiet(ws, _CLOSE_TAKEOVER, "evicted by operator"))
        rec.last_seen = -1e9                      # stale immediately (finite: view() still renders an age)
        rec.stale = True
        rec.node_key = secrets.token_urlsafe(9)   # its old key no longer reclaims anything
        rec.displaced_keys.clear()
        rec.player_id = None
        rec.gun_name = rec.gun_tail = rec.gun_fw = None
        self.stats["evicted"] += 1
        log.warning("node %s evicted by operator", node_id)
        return True

    def _set_player(self, rec: NodeRecord, pid: str | None) -> None:
        """Keep NodeRecord.player_id truthful: one record per player (the holder check keys on it)."""
        if pid is None:
            return
        rec.player_id = pid
        for other in self.nodes.values():
            if other is not rec and other.player_id == pid:
                other.player_id = None

    async def _on_hello(self, ws, env: dict) -> NodeRecord:
        body = env["body"]
        node_id = str(body["node_id"])
        rec = self.nodes.get(node_id)
        presented_key = str(body.get("node_key") or "")
        created = rec is None
        if rec is None:
            rec = NodeRecord(node_id=node_id, node_key=secrets.token_urlsafe(9))
            self.nodes[node_id] = rec
        try:
            return await self._hello_gate(ws, body, rec, presented_key)
        except _Rejected:
            if created:
                self.nodes.pop(node_id, None)     # a rejected stranger leaves no record behind (net.md §8 memory)
            raise

    async def _hello_gate(self, ws, body: dict, rec: NodeRecord, presented_key: str) -> NodeRecord:
        node_id = rec.node_id
        # A28.2: the secret's one job is keeping internet strangers off the node socket, so it is
        # checked FIRST — before any record is touched — and only for a hello that came through the
        # tunnel while the tunnel is up.
        if not self._secret_ok(ws, body):
            self.stats["quarantined"] += 1
            log.warning("hello for %s arrived over a PUBLIC path without the join secret — closing 4004", node_id)
            # Suppressed: if the close itself raises, the exception escapes past `_on_hello`'s
            # `except _Rejected` and the stranger's NodeRecord is never swept.
            with contextlib.suppress(Exception):
                await ws.close(_CLOSE_NO_SECRET, "no_secret")
            raise _Rejected()
        if node_id in self._utility_handoffs:
            # A utility identity cannot reconnect/change underneath the HUD welcome that is consuming it.
            self.stats["rejected"] += 1
            await ws.close(_CLOSE_INUSE, "utility role handoff in progress")
            raise _Rejected()
        if rec.ws is None and rec.hello_ok and not _key_eq(presented_key, rec.node_key):
            if self._fresh(rec):
                # A8: a known node_id that dropped a beat ago is still its owner's — a keyless hello must not
                # take it (the owner's reconnect-with-key would then be locked out). Only a STALE record may
                # be re-claimed without the key (wiped storage), and then the key rotates.
                self.stats["rejected"] += 1
                log.warning("rejected keyless hello for fresh node %s", node_id)
                await ws.close(_CLOSE_INUSE, "node in use")
                raise _Rejected()
            rec.node_key = secrets.token_urlsafe(9)
        elif rec.ws is not None and rec.ws is not ws:
            # A8: a live node_id is only handed over if the newcomer proves the key, or the old
            # socket has gone unresponsive (stale). Otherwise a rogue hello can't kick a player.
            if self._fresh(rec) and not _key_eq(presented_key, rec.node_key):
                self.stats["rejected"] += 1
                log.warning("rejected hello for live node %s (bad/absent key)", node_id)
                await ws.close(_CLOSE_INUSE, "node in use")
                raise _Rejected()
            self.stats["takeovers"] += 1
            log.warning("takeover of node %s by a new socket", node_id)
            old = rec.ws
            rec.ws = ws                           # own the record BEFORE awaiting: a simultaneous keyed hello then sees a live socket
            with contextlib.suppress(Exception):
                await old.close(_CLOSE_TAKEOVER, "taken over")
            if rec.ws is not ws:                  # …and took it over from us meanwhile
                raise _Rejected()
        # A8 (gun): the same fresh-holder rule as bind, applied BEFORE hydrate — hydrate rebinds the
        # player to this node, so a keyless hello carrying a copied (or case/tail-varied) gun name must never reach it.
        _gun_raw = body.get("gun")
        gun0 = _gun_raw if isinstance(_gun_raw, dict) else {}
        gun_name_new, gun_tail_new = str(gun0.get("name") or ""), str(gun0.get("tail") or "")
        if gun_name_new or gun_tail_new:
            if self._claim_gun(rec, presented_key, gun_name_new, gun_tail_new, "hello") is not None:
                await ws.close(_CLOSE_INUSE, "gun in use")
                raise _Rejected()
        rec.ws = ws
        rec.hello_ok = True
        rec.node_type = str(body.get("node_type", "phone"))
        if rec.node_type == "utility":
            # F490: a station speaks for no player. Keeping the id the node held as a phone fired it back to `_on_node`
            # on the node's next HUD hello, which bound the old player again with a gun nobody owns.
            rec.player_id = None
        rec.app_ver = str(body.get("app_ver", ""))
        # A28.3: `reach` is MC's own observation of the socket in front of it, NOT the node's claim.
        # `hello.via` is a client-supplied string, and it feeds `coverage()` (which gates a mode) and the
        # readiness amber (which un-blocks a start) -- a phone could assert its way past both. Keep the
        # claim beside the stamp so a disagreement is visible in diagnostics rather than silent.
        rec.via = "backhaul" if self.through_backhaul(ws) else "lan"
        claimed = str(body.get("via") or "")
        rec.via_claimed = claimed if claimed in ("lan", "backhaul") else None
        if rec.via_claimed and rec.via_claimed != rec.via:
            log.info("node %s says via=%s; the socket says %s", node_id, rec.via_claimed, rec.via)
        if gun0:
            rec.gun_name = gun0.get("name") or rec.gun_name
            rec.gun_tail = gun0.get("tail") or rec.gun_tail
            rec.gun_fw = gun0.get("fw") or rec.gun_fw
        seq_next = body.get("seq_next")
        if isinstance(seq_next, int) and seq_next <= rec.seq_hi:
            log.warning("node %s storage reset: seq_next=%d < seq_hi=%d", node_id, seq_next, rec.seq_hi)
            rec.seq_reset = True
            rec.holes.clear()       # F513: a wiped phone holds none of the refused facts any more
            rec.hole_refusals.clear()
            rec.hole_opened.clear()
            rec.lost_seqs.clear()
            rec.lost_hi = 0
        # F513 (Opus r1/r2): restart each hole's grace on hello. A disconnect longer than HOLE_GRACE_S would otherwise leave
        # every hole stale, and a status the phone sends before its ring flush (an onState('bound') callback) could then
        # expire a hole whose resend is about to arrive. Only the heartbeat path applies the grace (`_ack_hi`).
        now = time.monotonic()
        for s in rec.holes:
            rec.hole_opened[s] = now
        self._touch(rec)

        # F184: the utility app and HUD deliberately use different persisted identities (`brxu` and
        # `brx`). The first HUD hello may prove ownership of the old utility identity with that node's
        # takeover key. Consume the old net record exactly once, so a copied node id cannot dismiss an
        # ITEMS card and a captured/replayed handoff cannot dismiss a future deployment of the phone.
        prior_utility_node_id = None
        prior = body.get("prior_utility")
        if isinstance(prior, dict) and rec.node_type == "phone":
            prior_id, prior_key = str(prior.get("node_id") or ""), str(prior.get("node_key") or "")
            old = self.nodes.get(prior_id)
            if (prior_id and prior_id != node_id and old is not None and old.node_type == "utility"
                    and prior_id not in self._utility_handoffs
                    and prior_key and _key_eq(prior_key, old.node_key)):
                prior_utility_node_id = prior_id
                self._utility_handoffs[prior_id] = node_id

        node_ctx = None
        if self._hydrate is not None:
            try:
                clean_body = dict(body)
                # F659: a PLAYER phone this MC home has never heard from, on the LAN. The session raises the host's line.
                # (checked in this order: a first hello over the backhaul must not use up the first LAN hello)
                if rec.node_type != "utility" and rec.via == "lan" and self.seen.add(node_id):
                    clean_body["new_phone"] = True
                clean_body.pop("prior_utility", None)       # the takeover key never reaches session code
                if type(clean_body.get("pending")) is not int or clean_body["pending"] < 0:
                    clean_body.pop("pending", None)         # F596: old or malformed hellos make no count claim
                if prior_utility_node_id:
                    clean_body["prior_utility_node_id"] = prior_utility_node_id
                node_ctx = self._hydrate(clean_body)
            except Exception:
                log.exception("hydrate callback failed for %s", node_id)
        if isinstance(node_ctx, dict):
            pid = node_ctx.get("player", {}).get("player_id") if isinstance(node_ctx.get("player"), dict) else None
            if pid:
                self._set_player(rec, pid)
        welcome = {"session_id": self.session_id, "server_t": E.now_ms(), "seq_hi": rec.seq_hi,
                   "started_at": self.started_at, "server_name": self.server_name,   # F659
                   "node_key": rec.node_key,
                   # A28.2: every welcome hands over both, so a phone that joined over the LAN before the
                   # tunnel existed — or typed the address — learns them without rescanning the QR.
                   "join": self.join_body()}
        if rec.via == "lan" and rec.node_type != "utility" and self.on_field_wifi(ws):
            welcome["field_wifi"] = fieldwifi.load(self.field_wifi_path)   # null: none saved, the phone drops its copy
        if prior_utility_node_id:
            welcome["prior_utility_consumed"] = True
        if node_ctx:
            welcome["node"] = node_ctx
        # A60: prove this is the MC install the phone trusted, and hand a trust key to a node that asks
        # for its first one. A utility phone has no takeover key and joins untrusted by design.
        if rec.node_type != "utility":
            challenge = body.get("mc_challenge")
            if valid_challenge(challenge):
                welcome["mc_proof"] = self.trust.proof(node_id, str(challenge), self.session_id)
            if body.get("mc_enroll") is True:
                # validated id, rate-limited per address; the nonce lets a lost welcome be re-issued (F346 a)
                key = self.trust.enroll(node_id, self._enrol_peer(ws), body.get("mc_enroll_nonce"))
                if key:
                    welcome["mc_trust"] = {"key": key}
        try:
            await ws.send(E.encode(E.make_envelope("welcome", welcome)))
        except BaseException:
            if prior_utility_node_id and self._utility_handoffs.get(prior_utility_node_id) == node_id:
                self._utility_handoffs.pop(prior_utility_node_id, None)
            raise
        if prior_utility_node_id:
            old = self.nodes.get(prior_utility_node_id)
            old_ws = self._drop_socket(old) if old is not None and old.ws is not None else None
            if old is not None:
                self.nodes.pop(prior_utility_node_id, None)
            self._utility_handoffs.pop(prior_utility_node_id, None)
            self._fire_node(rec, prior_utility_node_id)
            if old_ws is not None and old_ws is not ws:
                with contextlib.suppress(Exception):
                    await old_ws.close(_CLOSE_TAKEOVER, "changed role")
        else:
            self._fire_node(rec)
        return rec

    def _fire_node(self, rec: NodeRecord, prior_utility_node_id: str | None = None, bind: bool = False) -> None:
        # F106(b): `rec.app_ver` has been captured from every hello since A13.5, but this dict never
        # carried it -- so `state.py _on_node`'s utility branch (`st["app_ver"] = n.get("app_ver") or ...`)
        # was reading a key that never arrived off a REAL socket, and `station.app_ver` stayed None
        # forever except on `FakeNet`, whose hand-rolled `simulate_*_hello` info dicts included it and
        # so never caught this.
        info: dict[str, Any] = {"node_id": rec.node_id, "node_type": rec.node_type, "app_ver": rec.app_ver}
        if prior_utility_node_id:
            info["prior_utility_node_id"] = prior_utility_node_id
        info["seq_hi"] = rec.seq_hi
        if rec.seq_reset:
            info["seq_reset"] = True       # F474: a seq below the clock watch's anchor proves nothing now
            rec.seq_reset = False
        if bind:
            info["bind"] = True        # F474: a bind is not a hello; `state.py _on_node` must not restart the clock gate
        if rec.via:
            info["reach"] = rec.via        # A28.3: MC's stamp — the only `reach` the NodeView ever gets
        if rec.via_claimed:
            info["reach_claimed"] = rec.via_claimed
        if rec.gun_name:
            info["gun_name"] = rec.gun_name
        if rec.gun_tail:
            info["gun_tail"] = rec.gun_tail
        if rec.player_id:
            info["player_id"] = rec.player_id
        for cb in self._on_node:
            r = self._call(cb, info)
            if isinstance(r, str):            # Session returns the player it bound (keeps the record truthful after a bind)
                self._set_player(rec, r)
        # F346 (b): an id that bound a player with a gun is a real phone, so its enrolment counts toward
        # the trust cap and is never dropped from the pool of ids that never bound.
        if rec.player_id and (rec.gun_name or rec.gun_tail) and rec.node_type != "utility":
            self.trust.confirm(rec.node_id)

    def _dispatch(self, rec: NodeRecord, env: dict, t_recv: int) -> None:
        # Only reachable from a live socket's message loop, i.e. after `start()` has set `_loop`.
        assert self._loop is not None, "_dispatch ran before the server's event loop was set"
        kind, body = env["kind"], env["body"]
        if kind == "hello":
            if str(body.get("node_id")) != rec.node_id:
                # one socket, one node_id: a second hello with another id would create a record sharing this socket
                self.stats["malformed"] += 1
                log.warning("node %s sent a hello for %r on its live socket — closing", rec.node_id, body.get("node_id"))
                ws = self._drop_socket(rec)
                self._loop.create_task(self._close_quiet(ws, _CLOSE_POLICY, "node_id changed"))
                return
            # a second hello on a live socket: treat as a refresh (re-hydrate), not an error
            self._loop.create_task(self._rehello(rec.ws, env))
            return
        if kind == "bind":
            self._on_bind(rec, body)
            return
        if kind == "event":
            self._ingest(rec, env["seq"], body, t_recv)
            self._send(rec, "ack", {"seq_hi": self._ack_hi(rec)})
            return
        if kind == "event_batch":
            applied = []
            for item in body["events"]:
                ev = self._ingest(rec, item["seq"], item, t_recv, fire=not self._on_batch)
                if ev is not None:
                    applied.append(ev)
            if self._on_batch and applied:
                for cb in self._on_batch:
                    self._call(cb, rec.node_id, applied, t_recv)
            self._send(rec, "ack", {"seq_hi": self._ack_hi(rec)})
            return
        if kind == "status":
            if rec.holes:
                # F513: the heartbeat is the only frame a connected phone sends once its facts stop; if a hole has
                # outlived HOLE_GRACE_S, give it up and ack here, so the phone prunes and its pending count drops.
                lowest = min(rec.holes)
                hi = self._ack_hi(rec, grace=True)
                if not rec.holes or min(rec.holes) != lowest:
                    self._send(rec, "ack", {"seq_hi": hi})
            body = dict(body)
            body.setdefault("node_id", rec.node_id)
            self._clock_sample(rec, env, t_recv, kind)
            for cb in self._on_status:
                self._call(cb, rec.node_id, body, t_recv)
            return
        if kind == "time_req":
            self._clock_sample(rec, env, t_recv, kind)
            self._send(rec, "time_res", {"t_node": body["t_node"], "server_t": E.now_ms()})
            return
        if kind == "station_action":
            # F453: ack every report by its envelope id, after MC handled it. A station resends a report until the
            # ack names it, so a resend whose first copy did arrive is acked again and not handled twice.
            # A handler that raised acks nothing, so the station sends the report again (at most 5 sends, each one logged).
            aid = env["id"]
            if aid not in rec.action_ids:
                try:
                    for cb in self._on_node_message:
                        cb(rec.node_id, kind, dict(body), t_recv)
                except Exception:
                    log.exception("station_action %s from %s raised; not acked", aid, rec.node_id)
                    return
                rec.action_ids.append(aid)
            self._send(rec, "action_ack", {"id": aid})
            return
        # ack_config / log_offer / log_data / ready
        for cb in self._on_node_message:
            self._call(cb, rec.node_id, kind, dict(body), t_recv)

    def _clock_sample(self, rec: NodeRecord, env: dict, t_recv: int, kind: str) -> None:
        t = env.get("t")
        if isinstance(t, int) and not isinstance(t, bool):
            for cb in self._on_clock:
                self._call(cb, rec.node_id, t, t_recv, kind)

    def _on_bind(self, rec: NodeRecord, body: dict) -> None:
        # Only reachable from a live socket's message loop, i.e. after `start()` has set `_loop`.
        assert self._loop is not None, "_on_bind ran before the server's event loop was set"
        gun_name = str(body.get("gun_name") or "")
        gun_tail = str(body.get("gun_tail") or "")
        # A8 takeover by gun (exact name OR the player it resolves to): only a fresh holder whose key this node
        # did not prove blocks; a stale one is displaced (hot-swap).
        if gun_name or gun_tail:
            if self._claim_gun(rec, rec.node_key, gun_name, gun_tail, "bind") is not None:
                ws = self._drop_socket(rec)
                self._loop.create_task(self._close_quiet(ws, _CLOSE_INUSE, "gun in use"))
                return
        rec.gun_name, rec.gun_tail = gun_name or rec.gun_name, gun_tail or rec.gun_tail
        # A8: the player binding is the server's (set by hydrate); a client-supplied player_id is never honoured.
        self._fire_node(rec, bind=True)

    async def _rehello(self, ws, env: dict) -> None:
        with contextlib.suppress(_Rejected):
            await self._on_hello(ws, env)

    async def _close_quiet(self, ws, code: int, reason: str) -> None:
        with contextlib.suppress(Exception):
            await ws.close(code, reason)

    def _ingest(self, rec: NodeRecord, seq: int, ev: dict, t_recv: int, fire: bool = True):
        """Per-node dedup (net.md §4): apply iff not seen and within the reorder window.
        Returns the applied ev (seq-stamped) or None on a replay. `fire=False` skips on_event
        (the batch path fires on_batch with the whole applied list instead)."""
        # a given-up seq is final (final pass L1): MC acked past it and told the operator it is lost, so a late copy is a
        # replay, never a second, contradictory store
        if seq in rec.lost_seqs or seq not in rec.holes and (seq in rec.applied or (seq <= rec.seq_hi and rec.seq_hi - seq > REORDER_WINDOW)):
            self.stats["replays"] += 1
            return None
        if seq <= rec.seq_hi and seq not in rec.applied and rec.seq_hi - seq <= REORDER_WINDOW:
            # late out-of-order fact inside the window: apply once
            pass
        rec.applied.append(seq)
        rec.holes.discard(seq)
        rec.hole_refusals.pop(seq, None)
        rec.hole_opened.pop(seq, None)
        if seq > rec.seq_hi:
            rec.seq_hi = seq
        self.stats["events"] += 1
        ev = dict(ev)
        ev["seq"] = seq                      # facts carry their seq on both the single and batch paths
        ev.setdefault("node_id", rec.node_id)
        if fire:
            for cb in self._on_event:
                self._call(cb, rec.node_id, ev, t_recv)
        return ev

    def _ack_hi(self, rec: NodeRecord, grace: bool = False) -> int:
        """F513: the seq the phone may prune up to: seq_hi, or just below the lowest fact MC refused and still lacks. A
        hole still open after HOLE_LIMIT later facts is given up here, on every ack (Opus r1: a phone that stays
        connected sends no further refused frame, so a check in _note_holes alone left the ack pinned). With `grace`, a hole
        the phone has not resent within HOLE_GRACE_S is given up too: only the heartbeat path passes it, because the
        phone starts heartbeats after its ring flush and the socket keeps order, so a heartbeat proves every resend
        it holds has already arrived (Codex r2: a batch ack mid-flush must never expire a hole a later batch fills)."""
        over = [s for s in rec.holes if rec.seq_hi - s > HOLE_LIMIT]
        if over:
            self._give_up_holes(rec, over, f"not resent within {HOLE_LIMIT} later facts")
        cutoff = time.monotonic() - HOLE_GRACE_S
        stale = [s for s in rec.holes if rec.hole_opened.get(s, cutoff) <= cutoff] if grace else []
        if stale:
            self._give_up_holes(rec, stale, f"not resent within {HOLE_GRACE_S:g} s")
        hi = max(rec.seq_hi, rec.lost_hi)
        return min(min(rec.holes) - 1, hi) if rec.holes else hi

    def _give_up_holes(self, rec: NodeRecord, seqs: list, why: str) -> None:
        """Ack past facts MC will never store, and say so once: one callback for the lot, so the operator's feed gets
        one line with a count (Session), never silence and never one row per fact."""
        seqs = sorted(set(seqs))
        for seq in seqs:
            rec.holes.discard(seq)
            rec.hole_refusals.pop(seq, None)
            rec.hole_opened.pop(seq, None)
            rec.lost_seqs.add(seq)
        # final pass (Codex High): a refused fact never raised seq_hi, so when the LATEST fact is the one given up, the ack
        # stopped one short and the phone held it forever. A given-up seq is final: the ack moves through it (`lost_hi`),
        # and a late copy of it is refused as a replay (`_ingest`). seq_hi itself stays the highest STORED fact, so a
        # give-up never pushes an earlier, still recoverable hole over HOLE_LIMIT (Codex r2).
        rec.lost_hi = max(rec.lost_hi, seqs[-1])
        if len(rec.lost_seqs) > HOLE_LIMIT:                    # bounded: a tombstone far below seq_hi can never come back
            rec.lost_seqs = {s for s in rec.lost_seqs if s > rec.seq_hi - HOLE_LIMIT}
        self.stats["holes_given_up"] = self.stats.get("holes_given_up", 0) + len(seqs)
        log.error("node %s: %d fact(s) from seq %d are lost (%s); acking past them", rec.node_id, len(seqs), seqs[0], why)
        for cb in self._on_node_message:
            self._call(cb, rec.node_id, "fact_unreadable", {"seq": seqs[0], "count": len(seqs), "why": why}, E.now_ms())

    def _note_holes(self, rec: NodeRecord, raw: Any) -> dict | None:
        """F513: an event frame MC refused still names its seq(s) when it parses as JSON; remember them as holes, unless
        MC already stored them. Best effort: a frame that is not JSON at all names nothing. A hole left open while
        HOLE_LIMIT later facts arrive is given up, loudly (the phone's own outbox-lost count is then the operator's view)."""
        import json as _json
        try:
            env = _json.loads(raw)
        except Exception:
            return None
        if not isinstance(env, dict):
            return None
        seqs: list[Any] = []
        salvaged: dict | None = None
        if env.get("kind") == "event":
            seqs = [env.get("seq")]
        elif env.get("kind") == "event_batch" and isinstance(env.get("body"), dict) and isinstance(env["body"].get("events"), list):
            # Codex r1: the envelope refuses a whole batch for one bad item; keep the items that pass on their own, hole
            # only the ones that fail, and hand the good ones back to be stored (when the envelope around them is sound)
            good, bad = [], []
            for item in env["body"]["events"]:
                try:
                    if not isinstance(item, dict) or not isinstance(item.get("seq"), int) or isinstance(item.get("seq"), bool):
                        raise E.EnvelopeError("bad_event", "item")
                    E.validate_event(item)
                    good.append(item)
                except Exception:
                    bad.append(item)
            seqs = [i.get("seq") for i in bad if isinstance(i, dict)]
            if good and bad:
                try:
                    salvaged = E.validate({**env, "body": {**env["body"], "events": good}})
                except Exception:
                    salvaged, seqs = None, [i.get("seq") for i in env["body"]["events"] if isinstance(i, dict)]
            elif good:      # every item is sound: the envelope itself was refused, so none of them is stored
                seqs = [i.get("seq") for i in good]
        permanent = []
        for s in seqs:
            if not isinstance(s, int) or isinstance(s, bool) or s <= 0 or s in rec.lost_seqs:
                continue
            if s in rec.holes:
                # a resend refused again: the phone resends the same bytes, so after HOLE_REFUSALS it never lands (brx4)
                rec.hole_refusals[s] = rec.hole_refusals.get(s, 1) + 1
                if rec.hole_refusals[s] >= HOLE_REFUSALS:
                    permanent.append(s)
            elif s > rec.seq_hi:
                # only a seq MC has never seen opens a hole: a refused BATCH also carries items MC stored long ago (beyond
                # the 256-seq applied window), and a hole on one of those would let a later resend score it twice (Opus r1)
                rec.holes.add(s)
                rec.hole_refusals[s] = 1
                rec.hole_opened[s] = time.monotonic()
        if permanent:
            self._give_up_holes(rec, permanent, f"refused {HOLE_REFUSALS} times")
        return salvaged

    def _touch(self, rec: NodeRecord) -> None:
        rec.last_seen = time.monotonic()
        if rec.stale:
            rec.stale = False
            for cb in self._on_return:
                self._call(cb, rec.node_id)

    async def _stale_loop(self) -> None:
        period = max(0.05, min(1.0, self.stale_after_ms / 4000.0))
        while True:
            await asyncio.sleep(period)
            now = time.monotonic()
            for rec in list(self.nodes.values()):
                age_ms = int((now - rec.last_seen) * 1000)
                if self._prunable(rec, now):
                    self.nodes.pop(rec.node_id, None)     # net.md §8: throwaway / evicted records don't accumulate
                    continue
                if not rec.hello_ok or rec.stale:
                    continue
                if age_ms >= self.stale_after_ms:
                    rec.stale = True
                    for cb in self._on_stale:
                        self._call(cb, rec.node_id, age_ms)

    @staticmethod
    def _call(cb: Callable, *args: Any) -> Any:
        try:
            return cb(*args)
        except Exception:
            log.exception("callback %r raised", getattr(cb, "__name__", cb))
            return None
