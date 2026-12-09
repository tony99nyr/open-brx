"""The 2026-12-06 field faults as chaos actions (brx-chaos-10p, 2026-12-08).

Field 2026-12-06 (docs/experiment-log/2026-12.md): four phones, a travel router, eight matches. What went wrong there,
played on the real MC stack:

* `wifi_exodus`: several phones leave the field Wi-Fi in the same moment (a range drop at the field edge) and stay out.
  A run that ends while they are out delivers their facts after the whistle, as CONNECT AND SYNC does (F699).
* `gun_lock` / `gun_recover`: a gun goes silent early in a match (F694). The phone says `gun_locked` on its
  heartbeats; after the power cycle it writes the head again, books the recovery DOWN (a death with no shooter,
  `desync: true`) and respawns on the normal path. MC must show the lock while it lasts and clear it after.
* `lan_move`: MC's LAN address changes (F697): MC hands out the new address and every phone's socket drops at
  once (a network change ends every TCP connection), then they all come back together.
* `mc_new_identity`: MC restarts with a NEW identity (F697: no `mc-install-secret`). Every phone's A60 proof fails,
  the player taps JOIN, and the phone enrols again (`Scenario.trust`).
* Backhaul phones are a scenario field (`Scenario.backhaul_nodes`): they join through the tunnel with the join
  secret, and `reach_matches_path` holds MC's stamp to the path each phone really took.
"""
from __future__ import annotations

import random

from ..mc.mcid import trust_key
from .kit import kit_of
from .registry import InvariantError, action, invariant
from .stack import until
from .world import TRUST_REJOIN_S, World


# ------------------------------------------------------------------------------- Wi-Fi exodus (F698, F699)
def _pick_exodus(world: World, rng: random.Random):
    up = [n.index for n in world.nodes if not n._paused and n.arm_state == "live"]
    if len(up) < 6:
        return None
    k = rng.randint(2, min(5, len(up) - 3))
    return {"nodes": sorted(rng.sample(up, k))}


@action("wifi_exodus", pick=_pick_exodus)
async def wifi_exodus(world: World, nodes: list[int]) -> None:
    """Several phones walk out of Wi-Fi range together. Each keeps playing and queues its facts; a `reconnect` (or
    the run's aftermath, after the whistle) brings each one back with its whole ring in one batch."""
    for i in nodes:
        await world.nodes[i].disconnect()


# ------------------------------------------------------------------------------- gun lock (F694)
def _row(world: World, i: int) -> dict:
    return world.session.nodes.get(world.nodes[i].node_id) or {}


def _pick_gun_lock(world: World, rng: random.Random):
    if any(n.gun_locked for n in world.nodes):
        return None                      # one lock at a time keeps the recover pairing readable in a trace
    cand = [n.index for n in world.alive_nodes() if n.link_up]
    return {"node": rng.choice(cand)} if cand else None


@action("gun_lock", pick=_pick_gun_lock)
async def gun_lock(world: World, node: int) -> None:
    """The gun stops answering (F694). The phone's heartbeat says `gun_locked: true` (engine.js `statusBody`, the
    power_cycle phase); MC must show it on the node's row."""
    n = world.nodes[node]
    n.gun_locked = True
    n.extra_status["gun_locked"] = True
    if n.link_up and not await until(lambda: _row(world, node).get("gun_locked") is True, 3.0):
        raise InvariantError("gun_lock_shown", f"node {node} says gun_locked on every heartbeat, MC's row never shows it")


def _pick_gun_recover(world: World, rng: random.Random):
    locked = [n.index for n in world.nodes if n.gun_locked]
    return {"node": rng.choice(locked)} if locked else None


@action("gun_recover", pick=_pick_gun_recover)
async def gun_recover(world: World, node: int) -> None:
    """The player power-cycles the gun. The phone relinks, writes the full head again (a fresh gun), books the
    recovery DOWN (a death named nobody: `shooter_num` 0, `desync: true`, engine.js `_gunRecoveryWrite`), and the
    lock line clears. The normal respawn path follows (`respawn`)."""
    n = world.nodes[node]
    n.gun_locked = False
    n.extra_status.pop("gun_locked", None)
    if n.kit is not None:
        n.kit = None                                    # the power cycle: a new gun
        kit_of(world, node)
    if n.alive and n.arm_state == "live":
        n.alive = False
        n.hp = 0
        n.emit({"type": "death", "shooter_num": 0, "shooter_team": 0, "desync": True})
    if n.link_up and not await until(lambda: "gun_locked" not in _row(world, node), 3.0):
        raise InvariantError("gun_lock_shown", f"node {node} recovered and stopped saying gun_locked, MC still shows it")


# ------------------------------------------------------------------------------- LAN address move (F697)
def _pick_lan_move(world: World, rng: random.Random):
    return {"host": f"192.168.{rng.choice((8, 1, 50))}.{rng.randint(2, 250)}"} if world.session.phase == "live" else None


@action("lan_move", pick=_pick_lan_move)
async def lan_move(world: World, host: str) -> None:
    """MC's LAN address changes mid-match (F697). MC's own watcher (`__main__._follow_lan_address`, one round) reads
    the new address and hands it out (the QR), and every phone socket on the field Wi-Fi drops at once, as a network
    change ends every TCP connection. A backhaul phone is on cellular and keeps its link. The phones come back together,
    each with its ring. ⚠ They redial the test socket on 127.0.0.1: the moved address is checked on the QR, not
    dialled. The Stick utility nodes are not dropped."""
    from ..mc.__main__ import _follow_lan_address
    assert world.stack is not None
    net, s = world.stack.net, world.session
    old_host, port = net.join_info()["url"].split("//", 1)[1].split("/")[0].rsplit(":", 1)
    await _follow_lan_address(net, s, old_host, int(port), lan_ip=lambda: host, ssid=lambda: None, interval=0,
                              rounds=1, mdns_timeout=0.5)
    world.stack.moved_url = s.lan.get("ws_url") or f"ws://{host}:{port}/ws"
    if host not in (s.lan.get("qr") or ""):
        raise InvariantError("lan_move_follows", f"MC moved to {host}, but the join QR still says {s.lan.get('qr')}")
    up = [n for n in world.nodes if not n._paused and n.index not in world.scenario.backhaul_nodes]
    for n in up:
        await n.disconnect()
    for n in up:
        n.reconnect()
    await until(lambda: all(n.link_up for n in up), 6.0)


# ------------------------------------------------------------------------------- MC identity (F697, A60)
def _pick_new_identity(world: World, rng: random.Random):
    # at most one change in the middle of a match: each costs the field about ten seconds of rejoining
    ok = world.scenario.trust and world.session.phase == "live" and world.stack is not None and world.stack.identities < 3
    return {} if ok else None


@action("mc_new_identity", pick=_pick_new_identity)
async def mc_new_identity(world: World) -> None:
    """MC restarts with a NEW identity (F697: the Mac had no `mc-install-secret`). Half the phones were relaunched
    (even indices): their autojoin dial is a VERIFY dial, the proof fails, and the player taps JOIN (about ten seconds,
    `TRUST_REJOIN_S`). The others only lost the socket: their redial is an enrol dial, which collects the new MC's key.
    Every phone must be back on a key that proves the new MC."""
    assert world.stack is not None
    offline_before = {n.index for n in world.nodes if n._paused}
    for n in world.nodes:
        n.verify = n.trust and n.index % 2 == 0 and not n._paused     # a phone out of Wi-Fi was not relaunched
    world.stack.new_identity()
    await world.restart_mc()
    trusted = [n for n in world.nodes if n.trust and n.index not in offline_before]
    if not await until(lambda: all(_joined(world, n) and _proves(world, n) for n in trusted), TRUST_REJOIN_S + 6.0):
        raise InvariantError("identity_rejoin", f"after a new MC identity, node(s) "
                                                f"{[n.index for n in trusted if not (_joined(world, n) and _proves(world, n))]} "
                                                f"never joined again on a key of the new MC")


def _joined(world: World, n) -> bool:
    """The node's hello was answered and MC bound it to its player again: a socket that only opened is not joined."""
    return (n.link_up and n._welcomed.is_set() and n.index < len(world.players)
            and world.session.node_player.get(n.node_id) == world.players[n.index]["player_id"])


def _proves(world: World, n) -> bool:
    assert world.stack is not None
    return trust_key(world.stack.install_secret, n.node_id) in n.trust_keys


@invariant("trust_keys_prove_current_mc")
def trust_keys_prove_current_mc(world: World) -> None:
    """`Scenario.trust` only: every connected trusting phone holds the key the CURRENT MC identity gives its node_id
    (A60). A phone with no such key plays unverified: MC refused its enrolment (the rate limit, a full pool)."""
    if not world.scenario.trust or world.stack is None:
        return
    for n in world.nodes:
        if n.trust and _joined(world, n) and not n.rejoin_pending and not _proves(world, n):
            closed = world.stack.net.trust.closed_reason
            raise InvariantError("trust_keys_prove_current_mc",
                                 f"node {n.index} is joined with no trust key of the current MC (it holds "
                                 f"{len(n.trust_keys)} older key(s)){'; MC issues no keys: ' + closed if closed else ''}")


@invariant("reach_matches_path")
def reach_matches_path(world: World) -> None:
    """`Scenario.backhaul_nodes` only (A28.3): MC stamps each connected phone's `reach` with the path it joined on,
    `backhaul` through the tunnel, `lan` on the field Wi-Fi, and the operator's coverage counts the backhaul phones.
    The path decision itself is the harness's (`ChaosNet.through_backhaul` reads the tunnel's header): this checks that
    MC carries it to the node row and the snapshot through drops, MC restarts and address moves."""
    if not world.scenario.backhaul_nodes:
        return
    on_backhaul = 0
    for n in world.nodes:
        if not _joined(world, n) or n.index in world.benched:
            continue
        want = "backhaul" if n.index in world.scenario.backhaul_nodes else "lan"
        got = (world.session.nodes.get(n.node_id) or {}).get("reach")
        if got != want:
            raise InvariantError("reach_matches_path", f"node {n.index} joined over the {want}, MC stamps it {got!r}")
        on_backhaul += want == "backhaul"
    # A range, not an equality: a phone the harness just dropped keeps its `reach` (and its count) until MC handles the
    # close, but MC never counts more backhaul phones than the scenario has
    shown = world.session.coverage()["on_backhaul"]
    if not on_backhaul <= shown <= len(world.scenario.backhaul_nodes):
        raise InvariantError("reach_matches_path", f"{on_backhaul} joined phone(s) are on the backhaul (of "
                                                   f"{len(world.scenario.backhaul_nodes)}), MC's coverage counts {shown}")


# ------------------------------------------------------------------------------- the bench (STAND DOWN)
def _never(world: World, rng: random.Random):
    return None


@action("bench_player", pick=_never)
async def bench_player(world: World, node: int) -> None:
    """Script-only, before START: the operator STANDS DOWN player `node` in the middle of LOBBY (`POST
    /api/players/{id}/standby`). The phone stays connected and gets `assign{standby: true}`: it holds no frames, is
    not in the match, and the push and START go on without it."""
    s = world.session
    pid = world.players[node]["player_id"]
    s.stand_down(pid)
    world.benched.add(node)
    if pid in s.players or pid not in s.standby:
        raise InvariantError("bench_parks_player", f"player {node} was stood down, MC still has them on the roster")
