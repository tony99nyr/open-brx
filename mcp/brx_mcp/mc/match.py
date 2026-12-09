"""The data held by one scheduled Mission Control match."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .scoring import Scorer
from .types import (FrameBundle, GameConfig, Player, RecapStationRow, ReleaseReason, STATION_ID_MAX,
                    STATION_TEAM_ANY, is_station_kind)


@dataclass
class MatchBlock:
    head: dict | None = None
    config: dict | None = None          # set with `head`: a readable block has both
    node_player: dict[str, str] = field(default_factory=dict)
    current_nodes: dict[str, str] = field(default_factory=dict)
    unbound_nodes: set[str] = field(default_factory=set)
    evicted_nodes: set[str] = field(default_factory=set)
    departed_stations: dict[str, RecapStationRow] = field(default_factory=dict)
    invalid_departed: int = 0


def snapshot_departed_station(row: object) -> RecapStationRow | None:
    """Read one frozen station tally from an untrusted JSON session snapshot."""
    if not isinstance(row, dict):
        return None
    nid, kind = row.get("node_id"), row.get("kind")
    sid, team, heard = row.get("id"), row.get("team"), row.get("heard")
    if not (isinstance(nid, str) and nid and is_station_kind(kind)
            and isinstance(sid, int) and not isinstance(sid, bool) and 1 <= sid <= STATION_ID_MAX
            and isinstance(team, int) and not isinstance(team, bool)
            and (team in (0, 1, 2, 3) or team == STATION_TEAM_ANY)
            and isinstance(heard, bool)):
        return None
    out: RecapStationRow = {"node_id": nid, "kind": kind, "id": sid, "team": team, "heard": heard}
    if kind == "respawn":
        revives = row.get("revives")
        if revives is not None and (not isinstance(revives, int) or isinstance(revives, bool) or revives < 0):
            return None
        out["revives"] = revives
    elif kind == "control":
        hold_ms, owner = row.get("hold_ms"), row.get("owner")
        if hold_ms is not None and (not isinstance(hold_ms, dict)
                                    or not all(isinstance(k, str) and isinstance(v, int)
                                               and not isinstance(v, bool) and v >= 0
                                               for k, v in hold_ms.items())):
            return None
        if owner is not None and (not isinstance(owner, int) or isinstance(owner, bool)
                                  or owner not in (0, 1, 2, 3, STATION_TEAM_ANY)):
            return None
        if "hold_ms" in row:
            out["hold_ms"] = None if hold_ms is None else dict(hold_ms)
        if "owner" in row:
            out["owner"] = owner
    return out


def parse_snapshot(block: object, roster_ids: Iterable[str]) -> MatchBlock:
    """Normalise the saved match fields without depending on a Session or store."""
    parsed = MatchBlock()
    if not isinstance(block, dict):
        return parsed
    mid, go, seq, cfg = (block.get(key) for key in ("match_id", "go_live_t", "seq", "config"))
    if isinstance(mid, str) and mid and isinstance(go, int) and isinstance(seq, int) and \
            isinstance(cfg, dict) and cfg.get("mode"):
        cd = block.get("countdown_s")
        parsed.head = {"match_id": mid, "go_live_t": go, "seq": seq,
                       "countdown_s": cd if isinstance(cd, int) else 0}
        if block.get("adopted"):
            parsed.head["adopted"] = True
        parsed.config = cfg
    roster = set(roster_ids)
    raw_np = block.get("node_player")
    parsed.node_player = {n: p for n, p in (raw_np.items() if isinstance(raw_np, dict) else ())
                          if isinstance(n, str) and isinstance(p, str) and p in roster}
    cur = block.get("current_nodes")
    parsed.current_nodes = {pid: nid for pid, nid in (cur.items() if isinstance(cur, dict) else ())
                            if isinstance(pid, str) and isinstance(nid, str) and pid in roster}
    unb = block.get("unbound_nodes")
    parsed.unbound_nodes = {n for n in (unb if isinstance(unb, list) else ()) if isinstance(n, str)}
    ev = block.get("evicted_nodes")
    parsed.evicted_nodes = {n for n in (ev if isinstance(ev, list) else ()) if isinstance(n, str)}
    raw_departed = block.get("departed_stations")
    if isinstance(raw_departed, list):
        for raw in raw_departed:
            row = snapshot_departed_station(raw)
            if row is None or row["node_id"] in parsed.departed_stations:
                parsed.invalid_departed += 1
                continue
            parsed.departed_stations[row["node_id"]] = row
    elif raw_departed is not None:
        parsed.invalid_departed = 1
    return parsed


@dataclass
class Match:
    head: dict | None = None
    scorer: Scorer | None = None
    played: dict[str, Player] | None = None
    nodes: dict[str, str] = field(default_factory=dict)
    current: dict[str, str] = field(default_factory=dict)
    evicted: set[str] = field(default_factory=set)
    unbound: set[str] = field(default_factory=set)
    departed_stations: dict[str, RecapStationRow] = field(default_factory=dict)
    frozen_stations: list[RecapStationRow] | None = None
    # node_id -> player_id as the whistle froze it (`Session._whistle_map`); `_whistle_add_back` measures later binds by it.
    whistle_base: dict[str, str] | None = None
    # The retired match (H2): late facts and the whistle add-back still reach its scorer; evict, unbind and whistle refuse.
    frozen: bool = False
    sync_nodes: dict[str, dict] = field(default_factory=dict)  # F596: only the match in hand
    finalised: bool = False
    resumed_push: bool = False   # F703: resumed after an MC restart from a match whose config was pushed (`_hot_join_open`)
    resumed_nodes: dict[str, str] = field(default_factory=dict)   # F703: node -> player the snapshot says played before the restart
    final_winner: dict | None = None
    released: bool = False  # once the result is released, later facts cannot restore the wait
    release_pending: bool = False  # in-process flush pending; after restart delivery waits for reconnect
    whistle_mono_ms: int | None = None
    whistle_wall_ms: int | None = None
    # Tony 2026-10-26: the wait is bounded. At this monotonic time MC releases without the rows still missing.
    release_due_mono: int | None = None
    release_reason: ReleaseReason | None = None  # what ended the wait (RecapSyncView.released_by)
    release_in_told: int | None = None  # the whole seconds left last broadcast; in process only
    result_changed: bool = False
    # Tony 2026-11-07: a Domination match ended on its target or its clock while a phone was silent. Its result waits for
    # the phones (no bound, hills do not block) or the operator's END NOW: a phone out of Wi-Fi may hold a capture.
    score_pending: bool = False
    end_reason: str | None = None
    ended_head: dict | None = None

    @classmethod
    def begin(cls, head: dict, scorer: Scorer, played: dict[str, Player], nodes: dict[str, str], *,
              current: dict[str, str] | None = None, evicted: set[str] | None = None,
              unbound: set[str] | None = None,
              departed_stations: dict[str, RecapStationRow] | None = None) -> Match:
        """Install the prepared fields for a scheduled, resumed or adopted match."""
        return cls(head=head, scorer=scorer, played=played, nodes=nodes,
                   current=current if current is not None else {},
                   evicted=evicted if evicted is not None else set(),
                   unbound=unbound if unbound is not None else set(),
                   departed_stations=departed_stations if departed_stations is not None else {})

    def clear_active(self) -> None:
        """Keep bindings and frozen rows when a match leaves play."""
        self.head = None
        self.scorer = None

    def evict(self, nid: str) -> None:
        if self.frozen:
            raise RuntimeError("retired match is frozen")
        self.evicted.add(nid)

    def unbind(self, nid: str) -> None:
        if self.frozen:
            raise RuntimeError("retired match is frozen")
        self.unbound.add(nid)

    def rebind(self, nid: str, *, clear_eviction: bool) -> bool:
        if self.frozen:
            raise RuntimeError("retired match is frozen")
        self.unbound.discard(nid)
        was_evicted = clear_eviction and nid in self.evicted
        if clear_eviction:
            self.evicted.discard(nid)
        return was_evicted

    def whistle(self, bindings: dict[str, str]) -> None:
        if self.frozen:
            raise RuntimeError("retired match is frozen")
        self.whistle_base = dict(bindings)

    def retire(self) -> Match:
        """Freeze the finished scorer while this Match keeps its binding sets.

        The retired Match carries only scorer, evicted, frozen_stations and whistle_base. Its head, played, nodes,
        current, unbound and departed_stations are empty and mean nothing: read the current Match for those."""
        if self.scorer is None:
            raise RuntimeError("no scorer to retire")
        return Match(scorer=self.scorer, evicted=set(self.evicted),
                     frozen_stations=self.frozen_stations,
                     whistle_base=dict(self.whistle_base) if self.whistle_base is not None else None,
                     frozen=True)

    def to_snapshot(self, *, live: bool, adopted: bool, config: GameConfig,
                    roster: dict[str, Player], node_player: dict[str, str],
                    synced_at_lobby: dict[str, bool], clock_suspect: Any,
                    bundles: dict[str, FrameBundle], acks: dict[str, dict],
                    store_path: str | None, sync_mono_ms: int) -> dict:
        """Write the running match block for session.json."""
        si = self.head or self.ended_head
        if si is None or self.scorer is None:
            raise ValueError("only a match in hand has a snapshot block")
        players = self.played if self.played is not None else roster
        return {"match_id": si["match_id"], "go_live_t": si["go_live_t"], "seq": si["seq"],
                "countdown_s": si.get("countdown_s", 0), "adopted": adopted,
                "live": live,   # F451: a resume after a backward clock step must not re-arm it
                **({"finished": True, "end_t": self.scorer.end_t,
                    "finalised": self.finalised, "final_winner": self.final_winner,
                    "released": self.released, "end_reason": self.end_reason,
                    "release_pending": self.release_pending,
                    "release_reason": self.release_reason,
                    **({"release_due_in_ms": max(0, self.release_due_mono - sync_mono_ms)}
                       if self.release_due_mono is not None and not self.released else {}),
                    "result_changed": self.result_changed,
                    **({"score_pending": True} if self.score_pending else {}),
                    "sync_nodes": {nid: {**{key: entry[key] for key in ("received", "status_received", "changed_t")
                                             if key in entry},
                                         "idle_ms": max(0, sync_mono_ms - entry.get("changed_mono", sync_mono_ms))}
                                   for nid, entry in self.sync_nodes.items()},
                    "whistle_base": self.whistle_base,
                    "frozen_stations": self.frozen_stations} if self.head is None else {}),
                "config": config, "players": {pid: dict(p) for pid, p in players.items()},
                "node_player": {nid: pid for nid, pid in {**self.nodes, **node_player}.items()
                                if pid in players},
                # cross-lane #1: each player's node right now, so a resume binds only that one (the map above keeps
                # every node the match ran, for the scorer). A resumed process keeps the restored rule until each phone
                # is back: before any re-hello the live map is empty, and a second restart lost it (0.4.19 review H2).
                "current_nodes": {**{pid: nid for pid, nid in self.current.items() if pid in players},
                                  **{pid: nid for nid, pid in node_player.items() if pid in players}},
                "evicted_nodes": sorted(self.evicted),
                "unbound_nodes": sorted(self.unbound),
                "synced_at_lobby": dict(synced_at_lobby),
                "clock_suspect": clock_suspect,
                "joined_t": dict(self.scorer.joined_t),
                "cap_recv": self.scorer.cap_recv,
                # F555: the stations' validated hill readings are not stored facts, so a replay cannot rebuild them
                "station_possession": {site: {str(tid): ms for tid, ms in per.items()}
                                       for site, per in self.scorer.station_possession_ms.items()},
                # milestone round 3: when each reading was received, and the pre-END bound for a late one
                "station_seen": dict(getattr(self.scorer, "station_seen_ms", {})),
                "station_pre_end": {site: {str(tid): ms for tid, ms in per.items()}
                                    for site, per in getattr(self.scorer, "station_pre_end", {}).items()},
                # milestone round 4: the in-play readings, so a whistle moved earlier after a restart can re-bound a site
                "station_history": {site: [[at, {str(tid): ms for tid, ms in per.items()}] for at, per in rows]
                                    for site, rows in getattr(self.scorer, "station_history", {}).items()},
                # F586: a hill the scorer could not verify; nothing else rebuilds the flag after a restart
                "station_unverified": sorted(getattr(self.scorer, "station_unverified", ())),
                # A88: the byte this match's hills tallied under; the next push moves the Session's, never this one
                **({"game_byte": self.scorer.game_byte} if getattr(self.scorer, "game_byte", None) is not None else {}),
                "alerts": self.scorer.match_state_alerts(),
                "departed_stations": [dict(row) for row in sorted(
                    self.departed_stations.values(), key=lambda row: row["node_id"])],
                "bundles": bundles, "acks": acks, "store_path": store_path}
