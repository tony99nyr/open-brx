"""python -m brx_mcp.mc.device_check: does your own device work as a player on Mission Control?

It starts the real MC server code (Session, NetServer, Compiler) on one socket, waits for ONE device, adds an
internal second player (the "peer", a MockNode) and drives one short team deathmatch. It prints PASS/FAIL per
check. The guide is docs/build-a-device.md.

It binds loopback only, unless you ask for the LAN with `--lan`. It uses a throwaway home folder, so it never
reads or writes ~/.brx-mcp. It never advertises on mDNS (a phone nearby would join it).

Exit codes: 0 every check passed, 1 at least one FAIL, 2 it could not run (missing package, port busy),
3 no FAIL but run it again (a death came too late to see the respawn).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import envelope as E
from .types import STALE_AFTER_MS, app_tier, compatible

PEER_NODE_ID = "check-peer"
PEER_GUN = ("Tactix-PEER", "PEER")
REDACT_KEYS = {"node_key", "secret", "key", "password", "mc_proof", "mc_challenge", "mc_enroll_nonce",
               "headset_pin", "field_wifi", "chunk", "server_name", "ssid", "ssid_name", "bssid", "ip", "hostname"}
EVENT_KINDS = ("event", "event_batch")


@dataclass
class Timing:
    countdown_s: int = 15
    time_limit_s: int = 120
    respawn_s: int = 10


FAST = Timing(countdown_s=5, time_limit_s=30, respawn_s=3)


@dataclass
class Check:
    name: str
    status: str          # PASS | FAIL | WARN | SKIP | RETRY
    wrong: str = ""
    fix: str = ""


class Stop(Exception):
    """A failed check that makes the rest of the run meaningless."""


# anything that could be an address; `ipaddress` decides
_ADDRESS = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])|[0-9A-Fa-f]*:[0-9A-Fa-f]*:[0-9A-Fa-f:.]*(?:%\w+)?")


def _hide_address(m: re.Match) -> str:
    text = m[0].rstrip(".")
    if text.startswith(":") and not text.startswith("::"):
        text = text[1:]
    try:
        ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return m[0]
    return m[0].replace(text, "<redacted-address>")


def scrub_text(text: str) -> str:
    """Every IP address and this computer's name, removed from one string."""
    text = _ADDRESS.sub(_hide_address, text)
    host = socket.gethostname()
    return re.sub(re.escape(host), "<redacted-host>", text, flags=re.I) if len(host) > 2 else text


def redact(value: Any) -> Any:
    """A copy of a message with keys, secrets, passwords, host names, Wi-Fi names and addresses removed."""
    if isinstance(value, dict):
        return {k: "<redacted>" if k in REDACT_KEYS and v not in (None, "") else redact(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return scrub_text(value) if isinstance(value, str) else value


def hint_for(err: E.EnvelopeError) -> str:
    return {
        "not_object": "Send one JSON object per WebSocket text message.",
        "version": 'Every message needs "v": 1.',
        "unknown_kind": 'Use a "kind" from the guide (the node-to-MC table).',
        "missing_field": "Add the named field. The guide lists the required fields of each message.",
        "bad_t": 'Every message needs "t": Unix time in MILLISECONDS (13 digits), not seconds.',
        "bad_event": "An event needs type, t, match_id, node_id, player_id and the fields of its type.",
        "oversize": "One message may be at most 64 KB.",
    }.get(err.reason, "See the guide.")


@dataclass
class Inbound:
    at: float            # time.monotonic()
    t_recv: int          # MC's clock, ms
    sock: int
    env: dict[str, Any]


class Recorder:
    """Everything that went over the wire to and from the device (never the peer)."""

    def __init__(self, trace: bool, out: Callable[[str], None]):
        self.trace, self.out = trace, out
        self.inbound: list[Inbound] = []
        self.outbound: list[tuple[float, dict[str, Any]]] = []
        self.errors: list[E.EnvelopeError] = []
        self.sizes: dict[str, int] = {}              # kind -> largest message MC sent the device, bytes
        self.closes: list[tuple[int | None, str]] = []
        self.sockets = 0
        self.too_big = False                         # the device closed with 1009: a message beat its size limit
        # the forced drop (ack/resend check)
        self.drop_armed = False
        self.dropped: dict[int, dict] = {}           # seq -> the event MC "lost"
        self.drop_sock: int | None = None

    def show(self, arrow: str, env: Any) -> None:
        if self.trace:
            self.out(f"{arrow} {json.dumps(redact(env), separators=(',', ':'))}")


class _Tap:
    """The server side of one socket: records, and can lose one event on purpose."""

    def __init__(self, ws: Any, rec: Recorder):
        self._ws, self._rec = ws, rec
        self._sock = 0
        self._peer = False
        self._dead = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ws, name)

    async def recv(self) -> Any:
        raw = await self._ws.recv()
        self._note_in(raw)
        return raw

    async def __aiter__(self):
        try:
            async for raw in self._ws:
                if self._note_in(raw):
                    yield raw
                if self._dead:
                    await self._ws.close(1012, "device_check: the link drops on purpose")
                    return
        finally:
            if not self._peer and getattr(self._ws, "close_code", None) == 1009:
                self._rec.too_big = True

    def _note_in(self, raw: Any) -> bool:
        """Record one message from the node. False = do not hand it to MC."""
        rec = self._rec
        try:
            env = E.decode(raw)
        except E.EnvelopeError as e:
            if not self._peer:
                rec.errors.append(e)
                if rec.trace:
                    rec.out(f"<- (not accepted: {e.reason}: {scrub_text(e.detail)}; {len(raw)} bytes)")
            return True
        body = env["body"]
        if env["kind"] == "hello" and not self._sock:
            self._peer = body.get("node_id") == PEER_NODE_ID
            rec.sockets += 1
            self._sock = rec.sockets
        if self._peer:
            return True
        rec.show("<-", env)
        if env["kind"] in EVENT_KINDS and rec.drop_armed and rec.drop_sock is None:
            rec.drop_sock, self._dead = self._sock, True
        if self._dead and rec.drop_sock == self._sock:
            if env["kind"] == "event":
                rec.dropped[env["seq"]] = body
            elif env["kind"] == "event_batch":
                rec.dropped.update({ev["seq"]: ev for ev in body["events"]})
            return False
        rec.inbound.append(Inbound(time.monotonic(), E.now_ms(), self._sock, env))
        return True

    async def send(self, text: Any) -> None:
        if not self._peer:
            env = json.loads(text)
            self._rec.outbound.append((time.monotonic(), env))
            size = len(text.encode("utf-8"))
            self._rec.sizes[env["kind"]] = max(size, self._rec.sizes.get(env["kind"], 0))
            self._rec.show("->", env)
        await self._ws.send(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if not self._peer and not self._dead:
            self._rec.closes.append((code, reason))
        await self._ws.close(code, reason)


def _make_net(rec: Recorder):
    from .net import NetServer

    class CheckNet(NetServer):
        async def _handler(self, ws) -> None:
            await super()._handler(_Tap(ws, rec))

    return CheckNet()


class DeviceCheck:
    # how long each step waits; the tests shorten them
    BAD_HELLO_GRACE_S = 5.0
    SYNC_WAIT_S = 15.0
    RESEND_WAIT_S = 20.0
    RESPAWN_MARGIN_S = 2

    def __init__(self, *, host: str = "127.0.0.1", port: int = 8766, timing: Timing | None = None,
                 wait_s: float = 300.0, death: bool = True, trace: bool = False,
                 out: Callable[[str], None] = print,
                 on_listening: Callable[[str], Any] | None = None,
                 on_live: Callable[[int, int], Any] | None = None,
                 advertise_host: str | None = None):
        self.host, self.port, self.timing, self.wait_s = host, port, timing or Timing(), wait_s
        self.death, self.out = death, out
        self.on_listening, self.on_live = on_listening, on_live
        self.advertise_host = advertise_host
        self.rec = Recorder(trace, out)
        self.checks: list[Check] = []
        self.session: Any = None
        self.death_cutoff = 0

    # ---------------- results ----------------
    def add(self, name: str, ok: bool, wrong: str = "", fix: str = "", *, warn: bool = False) -> bool:
        status = "PASS" if ok else ("WARN" if warn else "FAIL")
        check = Check(name, status, "" if ok else wrong, "" if ok else fix)
        self.checks.append(check)
        self.out(f"  {status}  {name}" + (f"\n        wrong: {check.wrong}\n        do:    {check.fix}" if not ok else ""))
        return ok

    def retry(self, name: str, why: str) -> None:
        self.checks.append(Check(name, "RETRY", why))
        self.out(f"  RETRY {name}: {why}")

    def skip(self, name: str, why: str) -> None:
        self.checks.append(Check(name, "SKIP", why))
        self.out(f"  SKIP  {name} ({why})")

    def require(self, name: str, ok: bool, wrong: str, fix: str) -> None:
        if not self.add(name, ok, wrong, fix):
            raise Stop(name)

    @property
    def failed(self) -> bool:
        return any(c.status == "FAIL" for c in self.checks)

    @property
    def again(self) -> bool:
        """No failure, but a check did not get its chance: run again."""
        return not self.failed and any(c.status == "RETRY" for c in self.checks)

    # ---------------- helpers ----------------
    async def _until(self, pred: Callable[[], Any], timeout: float, step: float = 0.05) -> Any:
        end = time.monotonic() + timeout
        while True:
            got = pred()
            if got or time.monotonic() >= end:
                return got
            await asyncio.sleep(step)

    def _got(self, kind: str) -> list[Inbound]:
        return [m for m in self.rec.inbound if m.env["kind"] == kind]

    def _statuses(self, since: float = 0.0) -> list[Inbound]:
        return [m for m in self._got("status") if m.at >= since]

    def _events(self) -> list[tuple[Inbound, int, dict]]:
        """Every event MC accepted from the device: (message, seq, event body)."""
        out = []
        for m in self.rec.inbound:
            if m.env["kind"] == "event":
                out.append((m, m.env["seq"], m.env["body"]))
            elif m.env["kind"] == "event_batch":
                out.extend((m, ev["seq"], ev) for ev in m.env["body"]["events"])
        return out

    def _bad_input(self) -> str:
        if self.rec.too_big:
            return (" Your device closed the socket with 1009 (message too big). Raise its WebSocket size limit "
                    "to 64 KB (see the guide).")
        if not self.rec.errors:
            return ""
        e = self.rec.errors[0]
        return f" MC rejected a message: {e.reason}: {e.detail}. {hint_for(e)}"

    # ---------------- the run ----------------
    async def run(self) -> bool:
        from ..chaos.stack import FakeArmory
        from .compile import Compiler
        from .mock_node import MockNode
        from .state import Session

        home = tempfile.mkdtemp(prefix="brx-device-check-")
        old_home = os.environ.get("BRX_MCP_HOME")
        os.environ["BRX_MCP_HOME"] = home
        net = _make_net(self.rec)
        net.field_wifi_path = Path(home) / "field_wifi.json"
        peer: MockNode | None = None
        ticker: asyncio.Task | None = None
        try:
            session = Session(Compiler(), net, FakeArmory())
            session.field_wifi_path = net.field_wifi_path
            await net.start(self.host, self.port, "/ws", advertise_host=self.advertise_host or self.host)
            url = net.join_info()["url"]
            session.refresh_join_info(net, url)
            session.set_config({"mode": "tdm", "time_limit_s": self.timing.time_limit_s,
                                "respawn": {"type": "auto", "delay_s": self.timing.respawn_s}})
            self.out(f"Mission Control check is listening on {url}")
            self.out("Start your device now and point it at that address.\n")
            if self.on_listening:
                self.on_listening(url)

            async def tick() -> None:
                while True:
                    session.tick()
                    await asyncio.sleep(0.2)
            ticker = asyncio.create_task(tick())

            with contextlib.suppress(Stop):
                hello = await self._check_hello()
                dev = session.add_player("DEVICE", team_id="red", gun_id=hello["gun"]["name"])
                other = session.add_player("PEER", team_id="blue", gun_id=PEER_GUN[0])
                peer = MockNode(f"ws://127.0.0.1:{net.port}/ws" if self.host == "0.0.0.0" else url,
                                node_id=PEER_NODE_ID, gun_name=PEER_GUN[0], gun_tail=PEER_GUN[1],
                                gun_echo="$LCD,0,0,0,0,0,0,*")
                await peer.start()
                await peer.wait_connected(10)
                await self._check_clock()
                self.session = session
                await self._check_config(session, dev["player_id"])
                await self._check_match(session, dev, other)
            self._check_wire()
        finally:
            if ticker:
                ticker.cancel()
            if peer:
                await peer.close()
            await net.stop()
            if old_home is None:
                os.environ.pop("BRX_MCP_HOME", None)
            else:
                os.environ["BRX_MCP_HOME"] = old_home
            shutil.rmtree(home, ignore_errors=True)
        self._summary()
        return not self.failed and not self.again

    async def _check_hello(self) -> dict:
        def arrived():
            return self._got("hello") or self.rec.errors

        await self._until(arrived, self.wait_s)
        if not self._got("hello"):
            # a bad hello closes the socket at once; give a retrying device a moment to send a good one
            await self._until(lambda: self._got("hello"), self.BAD_HELLO_GRACE_S if self.rec.errors else 0)
        hellos = self._got("hello")
        self.require("connects and sends a valid hello", bool(hellos),
                     (self._bad_input().strip() or
                      (f"nothing connected in {self.wait_s:.0f} s." if not self.rec.sockets else "no hello arrived.")),
                     "Open ws://<address>:<port>/ws and send `hello` first, within 5 s. "
                     "On the LAN, run with --lan and allow the port in your firewall.")
        body = hellos[0].env["body"]
        gun = body.get("gun") if isinstance(body.get("gun"), dict) else {}
        self.require("hello names the gun", bool(gun.get("name")),
                     "hello has no gun.name.", 'Send "gun": {"name": the BLE advert name, "tail": its last part, "fw": ...}.')
        self.add("hello gives gun.tail and gun.fw", bool(gun.get("tail") and gun.get("fw")),
                 "gun.tail or gun.fw is missing.", "Send both. The console shows them to the host.", warn=True)
        self.require('node_type is not "utility"', body.get("node_type") != "utility",
                     'node_type "utility" means a station, never a player.', 'Send "node_type": "companion".')
        self.require(f"app_ver passes the version gate ({app_tier()}.x)", compatible(body.get("app_ver")) is True,
                     f"app_ver {body.get('app_ver')!r} does not pass, so MC refuses START.",
                     f'Send "app_ver": "{app_tier()}.0+yourname". This is a temporary rule: see the guide.')
        return body

    async def _check_clock(self) -> None:
        def synced():
            return any(m.env["body"].get("synced") is True for m in self._statuses())

        got = await self._until(lambda: synced() and self._got("time_req"), self.SYNC_WAIT_S)
        self.require("sends status heartbeats", bool(self._statuses()),
                     "no `status` message arrived." + self._bad_input(),
                     "Send `status` every 2 s, with node_id, arm_state and synced, and no seq.")
        self.require("syncs its clock", bool(got),
                     ("no `time_req` arrived." if not self._got("time_req") else 'status never said "synced": true.'),
                     'Send a burst of `time_req` after welcome, work out the offset from `time_res`, then send "synced": true. '
                     "MC refuses START until you do.")

    async def _check_config(self, session: Any, pid: str) -> None:
        refusal = ""

        def push() -> bool:
            nonlocal refusal
            try:
                session.push_config()
                return True
            except ValueError as e:
                refusal = str(e)
                return False

        pushed = await self._until(push, 15.0, step=0.25)
        self.require("is ready for the game config", bool(pushed), f"MC refused the push: {refusal}",
                     "Fix what MC names. Check your status `preflight` and `synced` fields.")
        cid = session.config["config_id"]
        got_config = await self._until(lambda: any(e["kind"] == "config" for _, e in self.rec.outbound), 10.0)
        self.require("stays connected to receive config", bool(got_config), "the socket was gone when MC sent `config`.",
                     "Keep the socket open." + self._bad_input()
                     + (f" MC closed your socket: {self.rec.closes}" if self.rec.closes else ""))

        def ack() -> dict | None:
            return next((m.env["body"] for m in reversed(self._got("ack_config"))
                         if m.env["body"].get("config_id") == cid), None)

        body = await self._until(ack, 20.0)
        stale = [m.env["body"].get("config_id") for m in self._got("ack_config")]
        self.require("acks the config", body is not None,
                     (f"`ack_config` named config_id {stale[-1]!r}, not {cid!r}." if stale else
                      "no `ack_config` arrived in 20 s.") + self._bad_input(),
                     "Write frames.head to the gun, then send `ack_config` with the config_id from that `config`. "
                     "A config message is about 11 KB or more: check your library's size limit.")
        assert body is not None
        self.require("the gun accepted the head", body.get("ok") is True and bool(body.get("gun_echo")),
                     f"ok={body.get('ok')!r}, gun_echo={body.get('gun_echo')!r}, err={body.get('err')!r}.",
                     "After the head, put the gun's own slot-0 $ALCD line in gun_echo and send ok: true.")
        row = next(r for r in session.readiness()["board"] if r["player_id"] == pid)
        echo, blockers = row.get("echo"), row["blockers"]
        self.require("the echo proves the weapon MC sent", echo == "proven" and not blockers,
                     "; ".join(blockers) or f"MC calls gun_echo {body.get('gun_echo')!r} {echo!r}, not 'proven'.",
                     "Write every frame of frames.head in order, then send the gun's own slot-0 $ALCD line. "
                     "A $LCD line, or another slot, proves nothing.")

    async def _check_match(self, session: Any, dev: Any, other: Any) -> None:
        pid = dev["player_id"]
        try:
            info = session.start(runway_s=self.timing.countdown_s)
        except ValueError as e:
            self.require("MC can start the match", False, str(e), "Fix what MC names.")
            return
        match_id, go = info["match_id"], info["go_live_t"]
        started = time.monotonic()
        go_mono = started + (go - E.now_ms()) / 1000.0
        self.out(f"\n  Match started. Go-live in {self.timing.countdown_s} s.")

        def live() -> Inbound | None:
            return next((m for m in self._statuses(started) if m.env["body"].get("arm_state") == "live"
                         and m.env["body"].get("alive") is True), None)

        first = await self._until(live, self.timing.countdown_s + 5.0)
        self.require("goes live at go_live_t", first is not None,
                     f'no status with arm_state "live" and alive true within 5 s of go-live.{self._bad_input()}',
                     'On `start`, send arm_state "armed". At go_live_t (MC clock) spawn the gun and send "live".')
        assert first is not None
        self.add("does not go live early", first.t_recv >= go - 1000,
                 f"it said live {go - first.t_recv} ms before go_live_t.",
                 "Compare go_live_t with your clock PLUS the offset from time_res.")

        tid = session.team(other["team_id"])["tid"]
        # a death after this (MC time, ms) leaves no time to see the respawn
        self.death_cutoff = go + (self.timing.time_limit_s - self.timing.respawn_s - self.RESPAWN_MARGIN_S) * 1000
        end_mono = go_mono + self.timing.time_limit_s
        if self.death:
            await self._check_death(pid, match_id, other, tid, end_mono)
        else:
            for name in ("sends a death event", "resends an event MC did not get", "respawns"):
                self.skip(name, "--no-death")
        await self._check_end(first.at, end_mono)

    async def _check_death(self, pid: str, match_id: str, other: Any, tid: int, end_mono: float) -> None:
        scorer, outcomes = self.session.match.scorer, {}     # MC's own verdict for each (node_id, seq)
        ingest = scorer.ingest

        def noting(node_id: str, ev: Any, t_recv: int, **kw: Any) -> str:
            result = ingest(node_id, ev, t_recv, **kw)
            outcomes.setdefault((node_id, kw.get("seq")), result)
            return result
        scorer.ingest = noting
        self.rec.drop_armed = True
        num = other["player_num"]
        self.out(f"\n  NOW: make your device die once, within {max(0, (self.death_cutoff - E.now_ms()) / 1000):.0f} s "
                 "(later leaves no time to respawn).")
        self.out(f"  The other player is player_num {num}, team id {tid}. Use a test button, or a second tagger.\n")
        if self.on_live:
            self.on_live(num, tid)

        left = max(1.0, end_mono - time.monotonic() + 2.0)   # through the whistle: a late death is still an event
        if not await self._until(lambda: self.rec.dropped, left):
            self.require("sends a death event", False, "no `event` arrived during the match." + self._bad_input(),
                         'Send {"kind":"event","seq":n,...,"body":{"type":"death",...}} when the gun reports 0 health.')
        dropped = dict(self.rec.dropped)
        self.out("  (MC dropped that event on purpose and closed the link. Your device must reconnect and send it again.)")
        # the link that was dropped, and the node on it
        node = next(m.env["body"]["node_id"] for m in self._got("hello") if m.sock == self.rec.drop_sock)

        def new_socks() -> set[int]:
            return {m.sock for m in self._got("hello")
                    if m.sock > (self.rec.drop_sock or 0) and m.env["body"]["node_id"] == node}

        def replayed() -> dict[int, dict]:
            socks = new_socks()
            return {seq: b for m, seq, b in self._events() if m.sock in socks}

        resent = await self._until(lambda: set(dropped) <= set(replayed()), self.RESEND_WAIT_S)
        if not new_socks():
            why = f"the device did not reconnect with the same node_id within {self.RESEND_WAIT_S:.0f} s."
            if any(code == 4003 for code, _ in self.rec.closes):
                why = "MC closed the new socket with 4003: the hello did not carry your node_key."
        else:
            why = f"it reconnected but did not send seq {sorted(dropped)} again."
        why += self._bad_input()
        self.require("resends an event MC did not get", bool(resent), why,
                     "Reconnect with the same node_id and the node_key from welcome. Keep every event until "
                     "`ack` names its seq or a higher one, and send the unacked ones again as `event_batch`.")

        def facts(body: dict) -> dict:
            return {k: v for k, v in body.items() if k != "seq"}

        back = replayed()
        changed = [seq for seq, body in dropped.items() if facts(back[seq]) != facts(body)]
        self.require("resends the event unchanged", not changed,
                     f"seq {changed[:3]} came back with a different body: MC would score the wrong fact.",
                     "Store each event as you first sent it, and send that again.")
        def verdicts() -> list[str | None]:
            return [outcomes.get((node, seq)) for seq in dropped]

        await self._until(lambda: None not in verdicts(), 5.0)
        self.require("MC applied the resent event", all(v in ("scored", "post_end") for v in verdicts()),
                     f"MC's verdict for seq {sorted(dropped)} was {verdicts()}: it did not count it.",
                     "Use the match_id from `start` and your own node_id and player_id in every event.")

        def death() -> tuple[Inbound, int, dict] | None:
            return next((x for x in self._events() if x[2]["type"] == "death"), None)

        got = await self._until(death, max(1.0, end_mono - time.monotonic() + 2.0))
        self.require("sends a death event", got is not None, "no death arrived during the match." + self._bad_input(),
                     "Send `death` when the gun reports 0 health.")
        assert got is not None
        msg, seq, body = got
        self.add("death names this match and this player",
                 body.get("match_id") == match_id and body.get("player_id") == pid,
                 f"match_id {body.get('match_id')!r} (want {match_id!r}), player_id {body.get('player_id')!r} (want {pid!r}).",
                 "Use match_id from `start` and player_id from `assign` or `welcome.node`. MC ignores other events.")
        self.add("event time is on MC's clock", abs(body["t"] - msg.t_recv) < 30_000 and body["t"] <= msg.t_recv + 2000,
                 f"t is {body['t'] - msg.t_recv} ms from the time MC got it.",
                 "Set t to your clock PLUS the offset from time_res, in milliseconds.")
        self.add("death names the shooter", body.get("shooter_num") == num,
                 f"shooter_num {body.get('shooter_num')!r}, the peer is {num}. Fine if a real tagger shot you.",
                 "Take shooter_num and shooter_team from the gun's last $HIR.", warn=True)
        self.add("sends hit_taken events", any(b["type"] == "hit_taken" for _, _, b in self._events()),
                 "no hit_taken arrived, so assists and accuracy are empty.",
                 "Send one hit_taken for each hit that removes health, armour or shield.", warn=True)
        await self._check_respawn(msg, match_id, end_mono)

    async def _check_respawn(self, death: Inbound, match_id: str, end_mono: float) -> None:
        delay = self.timing.respawn_s
        died_t = next(b["t"] for _, _, b in self._events() if b["type"] == "death")

        def respawn() -> dict | None:
            return next((b for _, _, b in self._events() if b["type"] == "respawn" and b.get("match_id") == match_id
                         and b["t"] >= died_t), None)

        wait = min(max(1.0, death.at + delay + 10.0 - time.monotonic()), max(1.0, end_mono - time.monotonic()))
        body = await self._until(respawn, wait)
        if body is None and died_t > self.death_cutoff:
            self.retry("respawns", "you died too late to see a respawn. Run the check again and die sooner.")
            return
        if not self.add("respawns", body is not None, f"no `respawn` event within {wait:.0f} s of the death.",
                        f"Respawn respawn.delay_s ({delay} s) after the death, then send a `respawn` event."):
            return
        assert body is not None
        took = (body["t"] - died_t) / 1000.0
        self.add("respawn waits for the delay", took >= delay - 1.0, f"it respawned after {took:.1f} s, not {delay} s.",
                 "Wait config.respawn.delay_s after the death.")

    async def _check_end(self, live_at: float, end_mono: float) -> None:
        def ended() -> Inbound | None:
            return next((m for m in self._statuses(live_at) if m.env["body"].get("arm_state") != "live"), None)

        self.out("\n  Waiting for the time limit...")
        got = await self._until(ended, max(0.0, end_mono - time.monotonic()) + 12.0)
        name = "ends the match itself at the time limit"
        if got is None:
            self.add(name, False, "it still said live after the time limit." + self._bad_input(),
                     "At go_live_t + time_limit_s * 1000 write frames.end and send arm_state kitted. Do not wait for MC.")
            return
        early = end_mono - got.at
        mc_ended = [at for at, e in self.rec.outbound if e["kind"] == "control" and e["body"].get("cmd") == "end"]
        if early > 1.0:
            self.add(name, False, f"it left live {early:.0f} s before the time limit.",
                     "End at go_live_t + time_limit_s * 1000, on MC's clock.")
        else:
            self.add(name, not mc_ended or got.at < mc_ended[0], "it ended only after MC sent `control` end.",
                     "Run your own timer: a player out of Wi-Fi range hears nothing from MC.")

    def _check_wire(self) -> None:
        if not self.rec.sockets and not self.rec.errors:
            return
        bad = {f"{e.reason}: {e.detail}": e for e in self.rec.errors}
        first = next(iter(bad.items()), None)
        self.add("every message is a valid envelope", not bad,
                 f"{len(self.rec.errors)} rejected. First: {first[0] if first else ''}",
                 hint_for(first[1]) if first else "")
        seen: dict[int, tuple] = {}
        clash = []
        for _, seq, b in self._events():
            key = (b.get("type"), b.get("t"))
            if seen.setdefault(seq, key) != key:
                clash.append(seq)
        self.add("never reuses a seq", not clash, f"seq {clash[:3]} names two different events.",
                 "Give every event the next number, also after a reconnect or a reboot.")
        gaps = [b.at - a.at for a, b in zip(self._statuses(), self._statuses()[1:]) if a.sock == b.sock]
        if gaps:
            self.add("status every 2 s", max(gaps) * 1000 < STALE_AFTER_MS,
                     f"a gap of {max(gaps):.1f} s: MC shows the player as stale after {STALE_AFTER_MS // 1000} s.",
                     "Send status on a 2 s timer. Do not block the loop during BLE writes.")

    def _summary(self) -> None:
        n = {s: sum(1 for c in self.checks if c.status == s) for s in ("PASS", "FAIL", "WARN", "SKIP")}
        if self.rec.sizes:
            big = sorted(self.rec.sizes.items(), key=lambda kv: -kv[1])[:4]
            self.out("\n  Largest messages your device was sent: " + ", ".join(f"{k} {v} bytes" for k, v in big))
        self.out(f"\n  {n['PASS']} passed, {n['FAIL']} failed, {n['WARN']} warnings, {n['SKIP']} skipped.")
        self.out("  RESULT: " + ("FAIL" if self.failed else "RUN AGAIN" if self.again else "PASS"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m brx_mcp.mc.device_check",
                                 description="Check your own device as a player against the real MC server code.")
    ap.add_argument("--port", type=int, default=8766, help="node WebSocket port (default 8766, 0 = any free port)")
    ap.add_argument("--lan", action="store_true", help="listen on the LAN, not only on this computer")
    ap.add_argument("--fast", action="store_true", help="short match: 5 s countdown, 30 s game, 3 s respawn")
    ap.add_argument("--no-death", action="store_true", help="skip the death, resend and respawn checks")
    ap.add_argument("--trace", action="store_true", help="print every message, with keys and secrets removed")
    ap.add_argument("--wait", type=float, default=300.0, help="seconds to wait for your device to connect")
    ap.add_argument("-v", "--verbose", action="store_true", help="also print the MC server's own log")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):          # a Windows console cannot print every character MC uses
        with contextlib.suppress(Exception):
            stream.reconfigure(errors="replace", line_buffering=True)   # type: ignore[union-attr]
    logging.basicConfig(level=logging.INFO if args.verbose else logging.CRITICAL, format="%(name)s %(message)s")
    if not args.verbose:
        logging.getLogger("websockets").setLevel(logging.CRITICAL)
    try:
        import websockets  # noqa: F401
    except ImportError:
        print("The `websockets` package is missing. Use the repo's .venv (run ./start.sh or start.cmd once).", file=sys.stderr)
        return 2
    host, advertise = "127.0.0.1", None
    if args.lan:
        from .net import lan_ip
        host, advertise = "0.0.0.0", lan_ip()
        print("Listening on the LAN. Anyone on this network can connect while this runs.")
    check = DeviceCheck(host=host, port=args.port, advertise_host=advertise, wait_s=args.wait,
                        timing=FAST if args.fast else Timing(), death=not args.no_death, trace=args.trace)
    try:
        if asyncio.run(check.run()):
            return 0
        return 3 if check.again else 1
    except OSError as e:
        print(f"Could not listen on port {args.port} ({e}). Stop the other program, or use --port.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 2


if __name__ == "__main__":
    sys.exit(main())
