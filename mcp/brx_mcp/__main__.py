"""Entry point.

  python -m brx_mcp            # run the MCP server (stdio)
  python -m brx_mcp --help     # this text; `<command> --help` (or -h) prints it too, and never connects
  (Ctrl-C ends a running game cleanly: the teardown is sent, then the tool exits 130. A game ends
   with the live $SIR table re-sent, so the gun is left hittable for the next run, F11)
  python -m brx_mcp scan [s]   # one-shot BLE scan (first-contact CLI)
  python -m brx_mcp identify <address>
  python -m brx_mcp probe <address> [seconds]    # send the app handshake ($CONNECT/$INIT/$PHONE), then listen
  python -m brx_mcp diagnose <address>           # firmware + battery + latency sweep
  python -m brx_mcp fleet [addr...]              # armory dashboard (scan + diagnose each)
  python -m brx_mcp listen <address> [seconds]   # read-only live console
  python -m brx_mcp startgame <address> [seconds] [respawn_s] [volume]
  python -m brx_mcp deathmatch <address> [minutes] [respawn_s] [volume] [weapon]
  python -m brx_mcp arena <addr1> <addr2> [...] [minutes] [respawn_s] [volume] [weapon]
  python -m brx_mcp fieldstart <addr...> [volume] [weapon]   # start, then disconnect
  python -m brx_mcp fieldresults <addr...> [listen_s]        # reconnect and report
  (startgame, deathmatch, arena, fieldstart take [--venue outdoor|indoor] (default outdoor) and
   [--friendly-fire]; they arm the head MC compiles for the mode and print the venue once)
  python -m brx_mcp extraction-sim                # narrated Extraction-mode demo (no BLE)
  python -m brx_mcp game-sim [mode]               # narrated M0 demo, any mode, no BLE
      modes: tdm ffa infection lms cs domination koth ctf extraction
  python -m brx_mcp play <mode> <addr...> [k=v]   # run a configured game LIVE (k=v: volume, outdoor, hp, ...)
      modes: tdm ffa infection lms cs domination koth ctf extraction
      a gun may carry a gamertag: <addr>@<Gamertag> (pushed to the gun via $NAME)
  python -m brx_mcp diag <address>                # output-command sweep using the official app's connect ritual
  python -m brx_mcp diag-game <address> [2guns] [ir]   # structured end-to-end test suite → scorecard
      three similarly-named commands, deliberately: `diagnose` READS one gun (firmware,
      battery, latency); `diag` WRITES the app's connect ritual and watches what each
      output command does; `diag-game` runs the whole catalog in brx_mcp/diag/ and prints
      a pass/fail scorecard.
  python -m brx_mcp ir-capture [port] [seconds]        # capture BRX IR frames via the ESP32 bridge
  python -m brx_mcp ir-emit <bits> [port] [repeat] [--gap MS] [--wait]  # emit an IR frame via the ESP32 bridge (--gap: F321, 0-10000 ms after each word)
      the command returns as soon as the board acks, but it keeps transmitting for
      ~0.15s per repeat (repeat=1000 is ~2.5 min) — pass --wait (any position) to
      block until it is actually done, or watch board A yourself
  python -m brx_mcp ir-range [port] [secs] [shots]     # walk-back range reading (hit-rate at a distance)
  python -m brx_mcp reset <address>                     # reset a tagger to clean idle (revive if dead, silence, headset dark)
  python -m brx_mcp rename <address> <name>             # set a tagger's persistent name over BLE ($NAME); power-cycle to see the advert update
  python -m brx_mcp enroll [name]                       # isolation enrol: ONE gun powered + cabled -> bind serial<->BLE address (+ rename)
  python -m brx_mcp usb-query [port]                    # read a cabled tagger's device record (headset PIN, serial, ...)
  python -m brx_mcp armory                              # QUERY the cabled tagger + print the accumulated gun<->headset inventory
  python -m brx_mcp sounds <words|category:...> [addr]  # search the on-gun sound catalog by words or category; with an address, PLAY each match
  python -m brx_mcp stage [--gun ADDR] [--ir COM7] [--mc URL] [--fake]   # the GUN STAGE: click-to-try page for one gun (docs/gun-stage.md)
      e.g. sounds "kill confirmed" · sounds category:voice:medal · sounds ids:VA7H,VA7E · sounds flag DF:F5:...
      add --audit (with an address) to step through interactively: label, play, your verdict -> ~/.brx-mcp/sound-audit.jsonl
  python -m brx_mcp soak <address> <pattern> <minutes> [--gap-ms N] [--block N --pause-ms N] [--log PATH]
      [--phone-pacing] [--phone-block-frames N --phone-block-pause-ms N]
      P0 screamers soak (docs/bench-screamers-2026-09-19.md Phase C): connects to one gun, probes
      liveness ($PING every 2s) throughout, replays a traffic pattern, and logs + classifies every
      LOCK-UP / LINK DROP / BAD FRAME. Patterns (brx_mcp/soak/patterns.py): match, match-x10,
      callsign, recoil-oscillate, burst-short, burst-weap. Ctrl-C ends cleanly with the summary.
      --phone-pacing (F283) sends each frame chunked and paced the way app/src/brxlink.js's
      WRITE_PACING paces the real phone (20-byte chunks, 8 ms between chunks of one frame, 18 ms
      after each frame), not this instrument's own flatter 20 ms-per-chunk pacing. A Phase C run
      counts as a pass only with this flag. --phone-block-frames/--phone-block-pause-ms override
      WRITE_PACING's block pause (ships off, 0/0, until a bench session finds a value for F269).
  python -m brx_mcp raw-bytes <address> (--segment TEXT ... | --stream FRAMES --repeat N)
      [--chunk 20] [--delay-ms D | --delays-ms a,b,c | --phone-pacing [--block-frames N --block-pause-ms P]]
      [--read-ms 2000] [--no-ping-after]
      [--with-response] [--allow-incomplete] [--confirm] [--log PATH]
      F269's bounded raw-byte helper (brx_mcp/rawbytes.py), for the screamers cases A4/A7/A7b/A7c/A8
      (docs/bench-screamers-2026-09-19.md) that need EXACT control of GATT write boundaries and
      inter-write delays, unlike `soak`/`send`/`send_batch` which always chunk+pace a frame
      themselves. SINGLE-QUOTE every frame: in double quotes the shell expands '$AMMO' to nothing.
      --segment sends each TEXT as its own GATT write, never re-chunked (A7b: '$AMMO,0,2' then
      '3,50,1,*' with --delays-ms 60). --stream FRAMES --repeat N repeats FRAMES (one frame, or
      several concatenated, e.g. ten A7 frames or two alternating A8 $WEAP frames) N times and splits
      the result at --chunk-byte ATT boundaries with NO application sleep by default (A7/A7c/A8's
      zero-gap stream); --delay-ms paces it evenly instead, and --phone-pacing paces it the way the
      phone does (each frame chunked alone at 20 B, 8 ms per chunk, 18 ms per frame: A7/A8's paced
      halves), with an optional block pause after every N frames (A7: --block-frames 10
      --block-pause-ms 300); it refuses --segment, --delay-ms, --delays-ms and --chunk. --delays-ms
      takes one delay per gap between segments (zero allowed). --read-ms listens after the plan, then prints reply counts and the
      last $ALCD/$HP frame (A4/A7b/A8 read the magazine there). A $PING,* then checks liveness: no
      $PONG within 10 s is reported (--no-ping-after skips it). --with-response is the F270
      comparison. Every frame the concatenated payload decodes to is checked against the command
      tables: a denied or hang-prone command (e.g. $DPLAY) is refused outright; --confirm is needed
      for an unknown command; --allow-incomplete for a deliberately truncated frame (A4). The bare
      '$*' parser reset is always allowed. Bytes before the first '$' or after a frame's '*' are
      refused: they could complete a frame the gun still holds.
  python -m brx_mcp connect-metrics <address> [--runs N] [--cold manual|warm] [--warm-off-s S]
      [--hold-s S] [--log PATH]
      P0 BLE setup-reliability metrics (docs/FOLLOWUPS.md F297): connects a fresh gun+headset pair
      N times (default 10) from cold and logs, per run, time to link, whether the first connect
      attempt succeeded, and whether the headset link dropped within the first 30 s (--hold-s) of
      the connect -- either the BLE link itself dropping or `$VERSION`'s headset token turning `?`.
      --cold manual (default) prompts before each run so you can power-cycle the gun AND headset for
      a real cold boot; --cold warm just disconnects and waits --warm-off-s (default 10) between
      runs, for a quick unattended rehearsal of the tool itself. Prints one line per run, then a
      summary (first-attempt success rate, link-time median/p90/max, headset-drop count).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import asyncio
import io
import json
import re
import sys
import time
from typing import Any, Sequence

# Wire tables and frame builders shared with the MC compiler: the CLI imports them, never copies.
from .gameconfig import (WEAPONS, CATALOGUE_WEAPONS, WEAPON_AMMO,
                         weapon_ammo, weapon_frame, warn_bench_variants)


def _print(obj: object) -> None:
    print(json.dumps(obj, indent=2))


async def _scan(duration_s: int) -> None:
    from .ble import ConnectionManager
    print(f"Scanning BLE for {duration_s}s ...", file=sys.stderr)
    results = await ConnectionManager().scan(duration_s)
    _print(results)
    brx = [d for d in results if d["has_uart_service"]]
    if brx:
        print(f"\n{len(brx)} device(s) advertise the Nordic UART service "
              "(likely BRX Gen2/3):", file=sys.stderr)
        for d in brx:
            print(f"  {d['address']}  rssi={d['rssi']}  name={d['name']!r}",
                  file=sys.stderr)
    else:
        print("\nNo Nordic-UART devices found. If the tagger is on and close, "
              "it may be Gen1 (Bluetooth Classic — pair it in the OS instead).",
              file=sys.stderr)


async def _identify(address: str) -> None:
    from .ble import ConnectionManager
    _print(await ConnectionManager().identify(address))


async def _listen(address: str, seconds: int, pair: bool = False) -> None:
    from .ble import ConnectionManager
    mgr = ConnectionManager()
    await mgr.connect(address, "cli", pair=pair)
    if pair:
        print("Paired + connected.", file=sys.stderr)
    print(f"Connected. Listening read-only for {seconds}s — pull the trigger, "
          "press buttons, get tagged...", file=sys.stderr)
    last_seq = 0
    for i in range(seconds):
        await asyncio.sleep(1)
        out = mgr.get_events("cli", since_seq=last_seq)
        for ev in out["events"]:
            print(f"[{ev['t_ms']:>7}ms] {ev['raw']}   {ev['parsed']}",
                  flush=True)
            last_seq = ev["seq"]
        if i % 5 == 4:
            state = ("CONNECTED" if mgr.sessions["cli"].client.is_connected
                     else "DISCONNECTED")
            print(f"--- {i + 1}s: link {state}", flush=True)
    await mgr.disconnect("cli")


async def _probe(address: str, listen_s: int) -> None:
    """Send the app-mode handshake ($CONNECT/$INIT/$PHONE), then listen.

    Finding from first session: the tagger sends nothing unsolicited outside
    app-controlled mode — this probes whether the handshake opens the tap.
    """
    from .ble import ConnectionManager
    mgr = ConnectionManager()
    await mgr.connect(address, "cli")
    print("Connected. Sending handshake sequence...", file=sys.stderr)
    for cmd in ("$CONNECT,*", "$INIT,*", "$PHONE,*"):
        result = await mgr.send("cli", cmd, reply_window_ms=800)
        print(f">> {cmd}")
        for r in result["replies_within_window"]:
            print(f"   << {r['raw']}")
    print(f"\nListening for {listen_s}s — press buttons / pull trigger now...",
          file=sys.stderr)
    last_seq = mgr.sessions["cli"].seq
    for _ in range(listen_s):
        await asyncio.sleep(1)
        out = mgr.get_events("cli", since_seq=last_seq)
        for ev in out["events"]:
            if ev["direction"] == "rx":
                print(f"[{ev['t_ms']:>7}ms] {ev['raw']}   {ev['parsed']}")
            last_seq = ev["seq"]
    await mgr.disconnect("cli")
    print("Probe complete.", file=sys.stderr)


# Verified against the official iOS Callsign app (protocol §7e). This is a
# transcription of a capture of a real game, not a guess — earlier versions of
# this sequence were reverse-engineered from the connect ritual and never made
# the gun go live. Three things turned out to matter:
#   1. $AMMO must be sent after spawn, or the gun is live with no ammunition.
#   2. All seven $BMAP entries, and $BMAP,0,0 again AFTER $SPAWN.
#   3. $SPAWN,,* with the empty token, not $SPAWN,*.
# Note the app does NOT send $PHONE.

# CLAUDE.md says 30 rather than the app's 100 ("painfully loud indoors").
# BUT verified 2026-08-23: at 30 the weapon fire audio is inaudible — the sounds
# resolve fine (R18/D0x all play), they are just too quiet to hear. The official
# app uses 69. Kept 30 as the documented default; override per-run on the CLI.
DEFAULT_VOLUME = 30


def volume_cmd(level: int) -> str:
    return f"$VOL,{level},0,*"


# The CLI arms a gun with the head MC compiles for the same inputs ("arm from compile.resolve()": a bench
# result must describe the frame we ship). `arm_frames` calls `Compiler().compile` on MC's own default config
# for the mode, with the venue the operator chose, and adds only what a CLI with no node has to add:
#   1. its own volume frame in place of the head's `$VOL` (the CLI takes volume as an argument);
#   2. the LIVE `$SIR` table (`bundle["sir_pool"][0]`) in place of the head's disarmed rows: MC's node writes
#      that table at T-3, the CLI has no node;
#   3. `--friendly-fire`: `$GSET` token 1 forced on, for probing (the mode's default is what MC writes);
#   4. a bench variant ("ar-bench-infinite", "charge-bench-infinite") swaps in its literal `$WEAP` tail;
#   5. a tail of `$PLAYX,0,*` and the countdown cue.
# The spawn, the respawn and the end come from the SAME bundle (`ArmPlan`), never from CLI lists:
#   spawn   = respawn_profile["spawn"] (the T-0 spawn; it maps the trigger itself);
#   revive  = headset.down.stop ($HLOOP,0,0, which the phone writes first) + respawn_profile["revive"], which
#             HOLDS the trigger ($BMAP,0,98); `trigger_live` follows after `trigger_ms`, as the phone does
#             (engine.js `_armAfterSpawn`); end = bundle["end"] (the teardown MC ships).
# Bench variants keep their own $AMMO rows in the spawn and the revive (the bundle carries the base weapon's).
# NOT reproduced (the CLI has no node): the phone's per-life `pset_pool` $PSET roll, the headset and gun LED
# takes after a spawn, and the F416 spawn check (pool probe, `$QUERY`, whole re-send). The phone writes no
# `$SIR` take at revive for this bundle (its pool holds one take and the table is already live); the real
# gap is a pool of MORE than one take, as with class sounds, which the CLI never rolls. The simplest faithful equivalent of F416 for `trigger_live`: one repeat if the write fails.
# The CLI no longer reads `gameconfig.WEAPON_TAILS` for primary, secondary or melee: they are the catalogue rows.
VENUES = ("outdoor", "indoor")
DEFAULT_VENUE = "outdoor"          # MVP is outdoors only (F410); an unknown venue would resolve to indoor in MC

# CLI weapon name -> MC catalogue id. "primary" is the burst rifle (R18), "secondary" the shotgun (T01).
_CLI_CATALOGUE_ID = {"primary": "burst_rifle", "secondary": "shotgun", "melee": "melee", **CATALOGUE_WEAPONS}
_BENCH_BASE_ID = {"ar-bench-infinite": "assault_rifle", "charge-bench-infinite": "charge_rifle"}
_FFA_MODES = ("ffa",)


def _catalogue():
    from .mc.compile import WeaponCatalog
    return WeaponCatalog()


def check_venue(venue: str) -> str:
    if venue not in VENUES:
        raise ValueError(f"unknown venue {venue!r}; choose from: {', '.join(VENUES)}")
    return venue


@dataclass(frozen=True)
class ArmPlan:
    """Every sequence one CLI gun needs, taken from one compiled bundle."""
    arm: list[str]
    spawn: list[str]
    revive: list[str]
    trigger_live: str
    trigger_ms: int
    end: list[str]


def arm_plan(mode: str = "tdm", venue: str = DEFAULT_VENUE, *, friendly_fire: bool = False,
             volume: int = DEFAULT_VOLUME, primary: str = "primary", secondary: str = "secondary",
             tid: int | None = None, player_num: int | None = None) -> ArmPlan:
    """The config phase, spawn, revive and end for one gun: MC's compiled bundle for `mode` and `venue` plus
    the CLI additions above. `tid` puts the gun on that team (0-3 only, F35); None = MC's default team for
    the mode. Runs MC's own `validate`, and raises ValueError with its errors.

    The end is MC's game-over end plus the live $SIR table (addition 6, F539): MC's end leaves the gun
    inert until the next match arms it, but a bench tool must never sign off on a bare `$CLEAR` (F11), or
    the next run finds a gun that ignores every hit."""
    from .mc.compile import Compiler
    from .mc.state import TEAM_DEFS, default_config
    from .mc.types import Player, Team
    check_venue(venue)
    cfg = default_config(mode)
    cfg["environment"] = "outdoor" if venue == "outdoor" else "indoor"
    teams = cfg["teams"]
    if tid is None:
        team = teams[0] if mode in _FFA_MODES else next(t for t in teams if t["tid"] == 1)
    else:
        team = next((t for t in teams if t["tid"] == tid), None)
        if team is None:
            team = next((t for t in TEAM_DEFS.values() if t["tid"] == tid and t["team_id"] != "ffa"),
                        Team(team_id=f"tid{tid}", name=f"TID {tid}", color="#ffffff", tid=tid))
            teams = cfg["teams"] = [*teams, team]
    ids = [_BENCH_BASE_ID.get(n, _CLI_CATALOGUE_ID.get(n)) for n in (primary, secondary)]
    if None in ids:
        raise ValueError(f"unknown weapon in {primary!r}/{secondary!r}; choose from: {', '.join(WEAPONS)}")
    player = Player(player_id="cli", player_num=player_num or 1, display="CLI", team_id=team["team_id"],
                    node_id=None, gun_id=None, voice="male", ready=True,
                    loadout={"weapons": [{"weapon_id": i} for i in ids if i]})
    compiler = Compiler()
    verdict = compiler.validate(cfg, [player])
    if verdict["errors"]:
        raise ValueError("MC refuses this arm: " + "; ".join(verdict["errors"]))
    bundle = compiler.compile(cfg, player, teams)
    head = list(bundle["head"])
    head[0] = volume_cmd(volume)                                          # addition 1
    sir = [i for i, f in enumerate(head) if f.startswith("$SIR,")]
    if not sir or sir != list(range(sir[0], sir[-1] + 1)):
        raise ValueError("the compiled head does not hold its $SIR rows as one block")
    pool = bundle.get("sir_pool")
    if not pool:
        raise ValueError("the compiler shipped no live $SIR table")
    head[sir[0]:sir[-1] + 1] = pool[0]                                    # addition 2
    if friendly_fire:                                                     # addition 3
        head = [("$GSET,1," + f.split(",", 2)[2]) if f.startswith("$GSET,") else f for f in head]
    ammo: dict[int, str] = {}
    for slot, name in ((0, primary), (1, secondary)):                     # addition 4
        if name in _BENCH_BASE_ID:
            head = [weap(slot, name, venue) if f.startswith(f"$WEAP,{slot},") else f for f in head]
            mag, res = WEAPON_AMMO[name]
            ammo[slot] = f"$AMMO,{slot},{mag},{res},1,*"

    def own_ammo(frames: list[str]) -> list[str]:
        return [ammo.get(int(f.split(",")[1]), f) if f.startswith("$AMMO,") else f for f in frames]

    rp = bundle.get("respawn_profile")
    down = (bundle.get("headset") or {}).get("down") or {}
    if not rp or not down.get("stop"):
        raise ValueError("the compiled bundle holds no respawn profile")
    return ArmPlan(arm=head + ["$PLAYX,0,*", bundle["cues"]["countdown"]],   # addition 5
                   spawn=own_ammo(rp["spawn"]),
                   revive=[down["stop"], *own_ammo(rp["revive"])],
                   trigger_live=rp["trigger_live"], trigger_ms=int(rp["trigger_ms"]),
                   end=list(bundle["end"]) + list(pool[0]))                    # addition 6


def arm_frames(mode: str = "tdm", venue: str = DEFAULT_VENUE, **kw) -> list[str]:
    """The config phase alone (`arm_plan(...).arm`)."""
    return arm_plan(mode, venue, **kw).arm


def _plan_or_exit(*a, **kw) -> ArmPlan:
    """`arm_plan`, or a clear message on stderr and exit 2, before anything is sent to a gun."""
    try:
        return arm_plan(*a, **kw)
    except ValueError as e:
        print(f"cannot arm: {e}", file=sys.stderr)
        sys.exit(2)


# Guns whose end sequence was started and has not finished. A second Ctrl-C can stop it after `$CLEAR`
# and before the `$SIR` rows, which leaves that gun ignoring every hit (F11, F539).
_ENDING: set[str] = set()


def _warn_unfinished_end(address: str) -> None:
    print(f"the end sequence did not finish on {address}: it may ignore every hit. "
          f"Run: python -m brx_mcp reset {address}", file=sys.stderr)


MAX_TEAM_GUNS = 4          # teams 0-3: the IR word's team field is 2 bits (F35)


def _check_gun_count(n: int) -> None:
    if n > MAX_TEAM_GUNS:
        print(f"cannot arm {n} guns on distinct teams: a team id above 3 makes teammates damage each "
              f"other (F35, the IR team field is 2 bits). Arm at most {MAX_TEAM_GUNS}.", file=sys.stderr)
        sys.exit(2)


async def _respawn(send, plan: ArmPlan) -> None:
    """The phone's respawn: the revive burst (it holds the trigger), then `trigger_live` after the weapon delay.
    The burst goes out with no per-frame reply wait (`fast=True`), so the hold is `trigger_ms` after the burst,
    about 0.5 s as on the phone (engine.js `_armAfterSpawn`), not 400 ms for every frame that follows
    `$BMAP,0,98`. A failed `trigger_live` write is sent once more (the F416 repair re-sends the same frame).
    If the task is cancelled or fails while the trigger is held, `trigger_live` goes out once, best effort,
    and the cancel or error then propagates: a held trigger is never left behind."""
    try:
        await send(plan.revive, "respawn", fast=True)
        await asyncio.sleep(plan.trigger_ms / 1000)
        try:
            await send([plan.trigger_live], "trigger live")
        except Exception as e:  # noqa: BLE001
            print(f"(trigger_live write failed: {type(e).__name__}: {e}; sending it again)", file=sys.stderr)
            await send([plan.trigger_live], "trigger live (repeat)")
    except BaseException:
        # a cancel or error anywhere above, the retry included: one more release attempt, then re-raise
        try:
            await send([plan.trigger_live], "trigger live (interrupted)")
        except Exception as e:  # noqa: BLE001
            print(f"(trigger_live write failed while interrupted: {type(e).__name__}: {e})", file=sys.stderr)
        raise


def cli_ammo(name: str) -> tuple[int, int]:
    """(magazine, reserve): the catalogue's, the same numbers its `$WEAP` frame carries."""
    if name in _CLI_CATALOGUE_ID:
        return _catalogue().spawn_ammo(_CLI_CATALOGUE_ID[name])
    return weapon_ammo(name)

# cli_ammo() is the (magazine, reserve) per weapon for the $AMMO frames sent after $SPAWN. The catalogue
# weapons (primary, secondary, melee, ar, charge) carry the numbers their $WEAP frame carries; the two bench
# variants come from gameconfig.WEAPON_AMMO. The $WEAP token positions that carry ammo are not confidently
# decoded, so these are stated explicitly rather than parsed back out of the frame.


def weap(slot: int, name: str, venue: str = DEFAULT_VENUE) -> str:
    """`$WEAP` frame for a CLI weapon name: the MC catalogue row for `venue`, or a bench variant's tail."""
    check_venue(venue)
    if name in _CLI_CATALOGUE_ID:
        return _catalogue().resolve(_CLI_CATALOGUE_ID[name], slot, environment=venue)
    return weapon_frame(slot, name, outdoor=venue == "outdoor")


def loadout_names(primary: str, secondary: str = "secondary") -> tuple[str, str]:
    """Slot 0 = chosen weapon, slot 1 = something to switch TO (never the same gun twice).

    Alt-fire is mapped to function 100 ($BMAP,1,100,...) which cycles weapons —
    with only slot 0 loaded it has nothing to cycle to and reloads instead
    (observed 2026-08-23). The official app always sends a melee in slot 4
    regardless of what the player picked, so we do too.
    """
    if secondary == primary:            # don't cycle between two identical guns
        secondary = "primary" if primary != "primary" else "secondary"
    warn_bench_variants(primary, secondary)      # once per process per variant
    return primary, secondary


def loadout(primary: str, secondary: str = "secondary", venue: str = DEFAULT_VENUE) -> list[str]:
    primary, secondary = loadout_names(primary, secondary)
    return [weap(0, primary, venue), weap(1, secondary, venue), weap(4, "melee", venue)]


# The firmware's own menu ranges (manual §7h) — offer what the gun offers.
RESPAWN_CHOICES = (0, 15, 30, 60)
DURATION_CHOICES = (5, 10, 15, 20, 30)


async def _deathmatch(address: str, minutes: int = 5, respawn_s: int = 15,
                      volume: int = 69, weapon: str = "primary", *, venue: str = DEFAULT_VENUE,
                      friendly_fire: bool = False) -> None:
    """Free-for-all deathmatch. Host owns the clock, the rules and the score.

    The tagger enforces nothing (§7g) — no clock, no score, no respawn. FFA per
    the manual (§7h) means no teams and friendly fire on, so every hit counts.

    The head is MC's FFA head (`arm_frames`), so `$GSET` t1 is whatever MC writes for FFA. Token 2
    stays at the measured-safe value 0; setting it to 1 cripples hit reception on the receiving gun.
    """
    from .ble import ConnectionManager
    if weapon not in WEAPONS:
        print(f"unknown weapon {weapon!r}; choose from: {', '.join(WEAPONS)}",
              file=sys.stderr)
        sys.exit(2)

    mgr = ConnectionManager()
    await mgr.connect(address, "cli")

    async def send_all(cmds, label, fast=False):
        print(f"--- {label}", file=sys.stderr)
        for cmd in cmds:
            await mgr.send("cli", cmd, reply_window_ms=0 if fast else 400)
            print(f">> {cmd}", flush=True)

    primary, secondary = loadout_names(weapon)
    plan = _plan_or_exit("ffa", venue, friendly_fire=friendly_fire, volume=volume,
                         primary=primary, secondary=secondary)

    hits = deaths = respawns = 0
    try:
        await send_all(plan.arm, f"configuring FFA ({weapon}, volume {volume})")
        await send_all(plan.spawn, "spawning")

        ends_at = time.monotonic() + minutes * 60
        print(f"\n*** DEATHMATCH LIVE — {minutes} min, respawn {respawn_s}s ***\n",
              file=sys.stderr)
        last_seq = mgr.sessions["cli"].seq
        dead_at = None

        while time.monotonic() < ends_at:
            await asyncio.sleep(1)
            for ev in mgr.get_events("cli", since_seq=last_seq)["events"]:
                last_seq = ev["seq"]
                if ev["direction"] != "rx":
                    continue
                raw = ev["raw"]
                if raw.startswith("$HIR,"):
                    hits += 1
                elif raw.startswith("$HP,0,") and dead_at is None:
                    deaths += 1
                    dead_at = time.monotonic()
                    print(f"   ** DOWN (death {deaths}) — respawn in {respawn_s}s",
                          file=sys.stderr)
                elif raw.startswith(("$HP,", "$ALCD,", "$LCD,")):
                    print(f"   {raw}", flush=True)

            remaining = ends_at - time.monotonic()
            if dead_at and time.monotonic() - dead_at >= respawn_s:
                if remaining > 5:
                    await _respawn(send_all, plan)
                    respawns += 1
                    last_seq = mgr.sessions["cli"].seq
                dead_at = None

        print(f"\n*** TIME — hits taken {hits}, deaths {deaths}, "
              f"respawns {respawns} ***", file=sys.stderr)
    finally:
        try:
            _ENDING.add(address)
            await send_all(plan.end, "ending game")
            _ENDING.discard(address)
        except Exception as e:  # noqa: BLE001 — link may already be gone
            print(f"(teardown skipped: {type(e).__name__}: {e})", file=sys.stderr)
            _warn_unfinished_end(address)
        await mgr.disconnect("cli")


async def _startgame(address: str, listen_s: int, respawn_s: int = 10,
                     volume: int = DEFAULT_VOLUME, *, venue: str = DEFAULT_VENUE,
                     friendly_fire: bool = False) -> None:
    """Run a real game: push config, spawn, then act as game host.

    Mirrors what the official app does (protocol §7e/§7f), including
    host-driven respawn — the gun does not revive itself.
    """
    from .ble import ConnectionManager
    plan = _plan_or_exit("tdm", venue, friendly_fire=friendly_fire, volume=volume)
    mgr = ConnectionManager()
    await mgr.connect(address, "cli")

    async def send_all(cmds: Sequence[str], label: str, fast: bool = False) -> None:
        print(f"--- {label}", file=sys.stderr)
        for cmd in cmds:
            result = await mgr.send("cli", cmd, reply_window_ms=0 if fast else 400)
            print(f">> {cmd}", flush=True)
            for r in result["replies_within_window"]:
                print(f"   << {r['raw']}", flush=True)

    try:
        await send_all(plan.arm, f"configuring (volume {volume})")
        await send_all(plan.spawn, "spawning (tagger goes live here)")
        print(f"\nLIVE. Listening {listen_s}s — pull the trigger, get tagged. "
              f"Auto-respawn {respawn_s}s after death.\n", file=sys.stderr)

        last_seq = mgr.sessions["cli"].seq
        dead_at: float | None = None
        deaths = 0
        for _ in range(listen_s):
            await asyncio.sleep(1)
            out = mgr.get_events("cli", since_seq=last_seq)
            for ev in out["events"]:
                if ev["direction"] == "rx":
                    print(f"[{ev['t_ms']:>7}ms] {ev['raw']}   {ev['parsed']}",
                          flush=True)
                    # $HP,0,0,0,* = death (§7f). Host owns the respawn.
                    if ev["raw"].startswith("$HP,0,") and dead_at is None:
                        dead_at = time.monotonic()
                        deaths += 1
                        print(f"   ** DEATH #{deaths} — respawning in "
                              f"{respawn_s}s", file=sys.stderr)
                last_seq = ev["seq"]

            if dead_at is not None and time.monotonic() - dead_at >= respawn_s:
                await _respawn(send_all, plan)
                dead_at = None
                last_seq = mgr.sessions["cli"].seq
        print(f"\n{deaths} death(s) handled.", file=sys.stderr)
    finally:
        try:
            _ENDING.add(address)
            await send_all(plan.end, "ending game")
            _ENDING.discard(address)
        except Exception as e:  # noqa: BLE001 — link may already be gone
            print(f"(teardown skipped: {type(e).__name__}: {e})",
                  file=sys.stderr)
            _warn_unfinished_end(address)
        await mgr.disconnect("cli")
    if address not in _ENDING:
        print("Done. The gun is idle and hittable; `reset` or a power cycle clears anything else.",
              file=sys.stderr)


async def _arena(addresses: list[str], minutes: int = 3, respawn_s: int = 15,
                 volume: int = 69, weapon: str = "primary", *, venue: str = DEFAULT_VENUE,
                 friendly_fire: bool = False) -> None:
    """Run one game across several taggers from a single host.

    Each tagger gets the same config but a distinct `$TID` (team id), which is
    also the experiment §7f could not run: with two players on default ids every
    `$HIR` read `1,1`, so shooter attribution stayed unconfirmed. Distinct ids
    should make the difference visible in the hit frames.
    """
    from .ble import ConnectionManager
    if weapon not in WEAPONS:
        print(f"unknown weapon {weapon!r}; choose from: {', '.join(WEAPONS)}",
              file=sys.stderr)
        sys.exit(2)

    _check_gun_count(len(addresses))
    primary, secondary = loadout_names(weapon)
    # one plan per gun, built (and validated) before anything connects: gun i is on team i (0-3, F35)
    plans = {i: _plan_or_exit("tdm", venue, friendly_fire=friendly_fire, volume=volume, primary=primary,
                              secondary=secondary, tid=i, player_num=i + 1) for i in range(len(addresses))}
    mgr = ConnectionManager()

    players = [(f"p{i}", addr, i) for i, addr in enumerate(addresses)]
    ending = False
    stats = {a: {"hits": 0, "deaths": 0, "respawns": 0, "respawn_failures": 0, "hir": []}
             for a, _, _ in players}
    tid_of = {a: t for a, _, t in players}
    respawns: dict[str, asyncio.Future] = {}

    async def push(alias: str, cmds: Sequence[str], fast: bool = False) -> None:
        for cmd in cmds:
            await mgr.send(alias, cmd, reply_window_ms=0 if fast else 350)

    def config_for(tid: int) -> list[str]:
        # distinct team per tagger (the head ends with its $TID); the countdown is fired separately, in unison
        return [f for f in plans[tid].arm if not f.startswith("$PLAY,VA81")]

    try:
        # Connect inside the try so a failure on tagger N still tears down the
        # taggers already connected (the finally disconnects every alias).
        for alias, addr, tid in players:
            print(f"connecting {alias} (team {tid}) -> {addr}", file=sys.stderr)
            await mgr.connect(addr, alias)

        # Configure every tagger CONCURRENTLY. Doing this serially made each
        # tagger count down as its own config finished, so players went live
        # seconds apart — one shooting while another was still counting.
        print(f"--- configuring {len(players)} taggers in parallel",
              file=sys.stderr)
        await asyncio.gather(*(push(alias, config_for(tid))
                               for alias, _addr, tid in players))

        # Countdown together, then spawn when it ends. VA81 measured ~2.7 s.
        print("--- 3... 2... 1...", file=sys.stderr)
        await asyncio.gather(*(push(alias, ["$PLAY,VA81,4,6,,,,,*"])
                               for alias, _addr, _tid in players))
        await asyncio.sleep(2.8)
        await asyncio.gather(*(push(alias, plans[tid].spawn)
                               for alias, _addr, tid in players))
        print("--- ALL LIVE", file=sys.stderr)

        ends_at = time.monotonic() + minutes * 60
        print(f"\n*** ARENA LIVE — {len(players)} taggers, {minutes} min ***\n",
              file=sys.stderr)
        seqs = {a: mgr.sessions[a].seq for a, _, _ in players}
        dead_at: dict[str, float | None] = {a: None for a, _, _ in players}

        async def respawn_gun(alias: str) -> None:
            # The main loop's own cursor (`seqs`) is the only one: a death or hit that lands while this task
            # runs is still read by the next poll.
            await _respawn(lambda cmds, _label, fast=False, a=alias: push(a, cmds, fast), plans[tid_of[alias]])

        def respawn_done(alias: str, task: asyncio.Future) -> None:
            """Count a respawn only on success; report a failure naming the gun. The arena's own end-of-match
            cancel (`ending`) is silent."""
            if task.cancelled():
                if not ending:
                    stats[alias]["respawn_failures"] += 1
                    print(f"[{alias}] respawn failed: cancelled", file=sys.stderr)
                return
            err = task.exception()
            if err is not None:
                stats[alias]["respawn_failures"] += 1
                print(f"[{alias}] respawn failed: {type(err).__name__}: {err}", file=sys.stderr)
            else:
                stats[alias]["respawns"] += 1

        while time.monotonic() < ends_at:
            await asyncio.sleep(1)
            for alias, _addr, _tid in players:
                for ev in mgr.get_events(alias, since_seq=seqs[alias])["events"]:
                    seqs[alias] = ev["seq"]
                    if ev["direction"] != "rx":
                        continue
                    raw = ev["raw"]
                    if raw.startswith("$HIR,"):
                        stats[alias]["hits"] += 1
                        stats[alias]["hir"].append(raw)
                        print(f"[{alias}] HIT  {raw}", flush=True)
                    elif raw.startswith("$HP,0,") and dead_at[alias] is None:
                        stats[alias]["deaths"] += 1
                        dead_at[alias] = time.monotonic()
                        print(f"[{alias}] ** DOWN — respawn in {respawn_s}s",
                              file=sys.stderr)
                    elif raw.startswith("$HP,"):
                        print(f"[{alias}] {raw}", flush=True)

                since_death = dead_at[alias]
                if since_death is not None and time.monotonic() - since_death >= respawn_s:
                    running = respawns.get(alias)
                    if running is not None and not running.done():
                        pass        # one respawn per gun at a time; the death stays pending until it ends
                    else:
                        if ends_at - time.monotonic() > 5:
                            # its own task: the other guns do not wait through this gun's trigger hold
                            task = asyncio.ensure_future(respawn_gun(alias))
                            task.add_done_callback(lambda t, a=alias: respawn_done(a, t))
                            respawns[alias] = task
                        dead_at[alias] = None

        print("\n*** TIME ***", file=sys.stderr)
        for alias, _addr, tid in players:
            s = stats[alias]
            print(f"  {alias} (team {tid}): hits {s['hits']}  deaths "
                  f"{s['deaths']}  respawns {s['respawns']}  respawn failures {s['respawn_failures']}",
                  file=sys.stderr)
            uniq = sorted(set(s["hir"]))
            for u in uniq[:6]:
                print(f"      distinct $HIR: {u}", file=sys.stderr)
    finally:
        # End the in-flight respawns first, so each one's own `finally` releases its trigger before the teardown.
        ending = True
        for task in respawns.values():
            task.cancel()
        await asyncio.gather(*respawns.values(), return_exceptions=True)
        _ENDING.update(addr for _, addr, _ in players)       # a Ctrl-C in one gun's end stops the rest too
        for alias, _addr, tid in players:
            try:
                await push(alias, plans[tid].end)
                _ENDING.discard(_addr)
            except Exception as e:  # noqa: BLE001 — link may already be gone
                print(f"({alias} teardown skipped: {type(e).__name__})",
                      file=sys.stderr)
                _warn_unfinished_end(_addr)
            try:
                await mgr.disconnect(alias)
            except Exception:  # noqa: BLE001
                pass


def _split_addrs(args: list[str]) -> tuple[list[str], list[str]]:
    """Split leading BLE addresses from trailing options.

    Address formats differ by platform — macOS/CoreBluetooth gives a 36-char
    UUID, Windows/WinRT and BlueZ give a 17-char MAC. Never pattern-match on
    one of them (an earlier version required a '-' and >20 chars, which found
    zero addresses on Windows). Instead: consume leading args until one looks
    like an option, i.e. an integer or a known weapon name.
    """
    addrs: list[str] = []
    for i, a in enumerate(args):
        if a.isdigit() or a in WEAPONS:
            return addrs, list(args[i:])
        addrs.append(a)
    return addrs, []


async def _fieldstart(addresses: list[str], volume: int = 69,
                      weapon: str = "primary", *, venue: str = DEFAULT_VENUE,
                      friendly_fire: bool = False) -> None:
    """Configure + spawn taggers, then DISCONNECT and leave them running.

    The experiment behind the range problem (followups A): does a tagger keep
    playing once the host goes away? Everything we have built so far assumes the
    laptop stays in BLE range, which it will not on a real field.
    """
    from .ble import ConnectionManager
    _check_gun_count(len(addresses))
    primary, secondary = loadout_names(weapon)
    plans = {i: _plan_or_exit("tdm", venue, friendly_fire=friendly_fire, volume=volume, primary=primary,
                              secondary=secondary, tid=i, player_num=i + 1) for i in range(len(addresses))}
    mgr = ConnectionManager()
    players = [(f"p{i}", a, i) for i, a in enumerate(addresses)]

    async def push(alias, cmds, fast=False):
        for c in cmds:
            await mgr.send(alias, c, reply_window_ms=0 if fast else 350)

    def cfg(tid):
        return [f for f in plans[tid].arm if not f.startswith("$PLAY,VA81")]

    live = False
    try:
        # Connect inside the try so a partial failure still disconnects the
        # taggers already connected (fieldstart ends by disconnecting anyway).
        for alias, addr, tid in players:
            print(f"connecting {alias} (team {tid})", file=sys.stderr)
            await mgr.connect(addr, alias)

        await asyncio.gather(*(push(a, cfg(t)) for a, _, t in players))
        print("--- 3... 2... 1...", file=sys.stderr)
        await asyncio.gather(*(push(a, ["$PLAY,VA81,4,6,,,,,*"])
                               for a, _, _ in players))
        await asyncio.sleep(2.8)
        await asyncio.gather(*(push(a, plans[t].spawn) for a, _, t in players))
        print("--- ALL LIVE", file=sys.stderr)
        live = True
    finally:
        # Always release every open link — the whole point is to leave the
        # taggers running standalone, and on failure we must not leak sessions.
        addr_of = {alias: addr for alias, addr, _ in players}
        failed = []
        for alias in list(mgr.sessions):
            try:
                await mgr.disconnect(alias)
            except Exception as e:  # noqa: BLE001
                failed.append(alias)
                print(f"!! could not disconnect {alias} ({addr_of[alias]}): {type(e).__name__}: {e}",
                      file=sys.stderr)
        if live and failed:
            print(f"\n*** GAME IS LIVE, but {len(failed)} disconnect(s) failed: {', '.join(failed)} ***\n"
                  "The host may still hold a link to them. Check before you walk out of range.\n"
                  "After the game, run:  python -m brx_mcp fieldresults <addrs...>",
                  file=sys.stderr)
        elif live:
            print("\n*** HOST DISCONNECTED — taggers are on their own ***\n"
                  "Go play out of range, then run:  python -m brx_mcp fieldresults <addrs...>",
                  file=sys.stderr)
    if failed:
        sys.exit(1)   # the game is live, but the host did not let go of every tagger


async def _fieldresults(addresses: list[str], listen_s: int = 12) -> None:
    """Reconnect after a field game and report whatever the taggers still know.

    Read-mostly on purpose: `$SP` is NOT sent, because $SP,99,* is half the panic
    sequence and would end a game rather than report on one. This connects,
    listens for anything unsolicited, then asks only for state we know is safe.
    """
    from .ble import ConnectionManager
    mgr = ConnectionManager()
    for i, addr in enumerate(addresses):
        alias = f"p{i}"
        print(f"\n=== {alias}  {addr} ===", file=sys.stderr)
        try:
            await mgr.connect(addr, alias)
        except Exception as e:  # noqa: BLE001
            print(f"  UNREACHABLE: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        print(f"  connected — listening {listen_s}s (press buttons / pull the "
              f"trigger to show whether it is still in a game)", file=sys.stderr)
        seq = mgr.sessions[alias].seq
        for _ in range(listen_s):
            await asyncio.sleep(1)
            for ev in mgr.get_events(alias, since_seq=seq)["events"]:
                seq = ev["seq"]
                if ev["direction"] == "rx":
                    print(f"  << {ev['raw']}", flush=True)
        r = await mgr.send(alias, "$PING,*", reply_window_ms=1200)
        print(f"  ping: {[x['raw'] for x in r['replies_within_window']]}",
              file=sys.stderr)
        await mgr.disconnect(alias)


async def _diagnose(address: str, volts_wait_s: int = 10) -> None:
    """Print a one-shot BLE diagnostic record for one tagger."""
    from .ble import ConnectionManager
    rec = await ConnectionManager().diagnose(address, volts_wait_s=volts_wait_s)
    _print(rec)


async def _fleet(addresses: list[str]) -> None:
    """Scan (or use given addresses) and print the armory dashboard."""
    from .ble import ConnectionManager
    result = await ConnectionManager().fleet_status(addresses or None)
    print(f"scanned {result['scanned']} devices; "
          f"{len(result['taggers'])} tagger(s):", file=sys.stderr)
    for t in result["taggers"]:
        batt = t.get("battery") or {}
        line = (f"  {t.get('name') or t['address'][:16]:20} "
                f"fw={t.get('firmware') or '?':8} "
                f"batt={batt.get('pack_v') or '?':>5}V "
                f"ping={t.get('pong_latency_ms') or '?':>4}ms "
                f"rssi={t.get('rssi') or '?'}"
                + ("" if t.get("reachable") else "  UNREACHABLE"))
        print(line, file=sys.stderr)
    _print(result)


async def _diag(address: str) -> None:
    """Output-command diagnostics using the official app's connect ritual
    (captured via HCI snoop): STOP → PLAYX → VOL → PLAY VA20. No $PHONE.

    Reconnects automatically if the tagger drops the link mid-sequence.
    """
    from bleak.exc import BleakError

    from .ble import ConnectionManager
    mgr = ConnectionManager()
    steps = [
        ("$STOP,*", "app-ritual: stop"),
        ("$PLAYX,0,*", "app-ritual: clear sounds"),
        ("$VOL,30,0,*", "app-ritual: volume 30 (kind to ears)"),
        ("$PLAY,VA20,3,9,,,,,*", "expect 'connection established' voice"),
        ("$VERSION,*", "expect $VERSION reply"),
        ("$GLED,1,0,1,0,10,,*", "LEDs GREEN?"),
        ("$PLAY,H29,,,,,,,*", "sound H29 playing?"),
        ("$GLED,1,1,0,0,10,,*", "LEDs RED?"),
        ("$PLAY,VA9E,,,,,,,*", "sound VA9E playing?"),
        ("$GLED,1,0,0,1,10,,*", "LEDs BLUE?"),
        ("$PLAY,V3M,,,,,,,*", "sound V3M playing?"),
        ("$GLED,1,1,1,1,10,,*", "LEDs WHITE?"),
    ]
    await mgr.connect(address, "cli")
    await asyncio.sleep(2)  # let the link settle before first write
    i = 0
    reconnects = 0
    while i < len(steps):
        cmd, expect = steps[i]
        try:
            result = await mgr.send("cli", cmd, reply_window_ms=600)
        except (BleakError, OSError) as e:
            reconnects += 1
            if reconnects > 5:
                print(f"!! giving up after 5 reconnects ({e})", flush=True)
                return
            print(f"!! link dropped at step {i} ({e}); reconnecting "
                  f"({reconnects}/5)...", flush=True)
            try:
                await mgr.disconnect("cli")
            except Exception:  # noqa: BLE001
                mgr.sessions.pop("cli", None)
            while True:
                await asyncio.sleep(3)
                try:
                    await mgr.connect(address, "cli")
                    await asyncio.sleep(2)
                    break
                except Exception as ce:  # noqa: BLE001
                    reconnects += 1
                    if reconnects > 5:
                        print(f"!! giving up: reconnect failed ({ce})",
                              flush=True)
                        return
                    print(f"!! reconnect failed ({ce}); retrying "
                          f"({reconnects}/5)...", flush=True)
                    mgr.sessions.pop("cli", None)
            continue
        print(f">> {cmd}    [{expect}]", flush=True)
        for r in result["replies_within_window"]:
            print(f"   << {r['raw']}", flush=True)
        i += 1
        await asyncio.sleep(4)
    print("\nListening 30s — press each button once, slowly...", file=sys.stderr)
    last_seq = mgr.sessions["cli"].seq
    for _ in range(30):
        await asyncio.sleep(1)
        out = mgr.get_events("cli", since_seq=last_seq)
        for ev in out["events"]:
            if ev["direction"] == "rx":
                print(f"[{ev['t_ms']:>7}ms] {ev['raw']}", flush=True)
            last_seq = ev["seq"]
    await mgr.disconnect("cli")
    print("Diag complete.", file=sys.stderr)


async def _soak(address: str, pattern: str, minutes: float, *, gap_ms: int = 0,
                block: int | None = None, pause_ms: int = 0, log_path: str | None = None,
                phone_pacing: bool = False, phone_block_frames: int = 0,
                phone_block_pause_ms: int = 0) -> None:
    """P0 screamers soak (docs/bench-screamers-2026-09-19.md Phase C). See brx_mcp/soak/ for the
    pattern catalog and the run loop; this is only the CLI glue: pick a log path (the same
    captures/ location `session_log`/`diag-game` already write under, `storage.capture_path()`),
    connect with the existing BLE code, run, print the summary."""
    from pathlib import Path

    from . import storage
    from .soak.patterns import PATTERNS

    if pattern not in PATTERNS:
        print(f"unknown pattern {pattern!r}; choose from: {', '.join(sorted(PATTERNS))}",
              file=sys.stderr)
        sys.exit(2)

    # deferred past the pattern check: `.ble` needs `bleak`, which is Windows-Python-only in this
    # repo's split (CLAUDE.md). A bad pattern name should fail on its own, not on a missing import.
    from .ble import ConnectionManager
    from .soak.runner import run_soak

    if log_path:
        path = Path(log_path)
    else:
        storage.ensure_dirs()
        label = f"soak-{pattern}-{address.replace(':', '')}-{int(time.time())}"
        path = storage.capture_path(label)
    pacing_note = " (phone pacing: F283)" if phone_pacing else ""
    print(f"# soak: {pattern} @ {address}, {minutes} min{pacing_note}, logging to {path}",
          file=sys.stderr)

    mgr = ConnectionManager()
    kwargs: dict[str, Any] = {}
    if phone_pacing:
        kwargs["phone_pacing"] = True
        if phone_block_frames:
            kwargs["phone_block_frames"] = phone_block_frames
        if phone_block_pause_ms:
            kwargs["phone_block_pause_ms"] = phone_block_pause_ms
    summary = await run_soak(mgr, address, pattern, minutes, gap_ms=gap_ms, block=block,
                             pause_ms=pause_ms, log_path=path, status=sys.stderr, **kwargs)
    print("\n" + summary.render())


def _dispatch_soak(rest: list[str]) -> None:
    gap_ms, block, pause_ms, log_path = 0, None, 0, None
    phone_pacing, phone_block_frames, phone_block_pause_ms = False, 0, 0
    positional: list[str] = []
    it = iter(rest)
    for a in it:
        if a == "--gap-ms":
            gap_ms = int(next(it))
        elif a == "--block":
            block = int(next(it))
        elif a == "--pause-ms":
            pause_ms = int(next(it))
        elif a == "--log":
            log_path = next(it)
        elif a == "--phone-pacing":
            phone_pacing = True
        elif a == "--phone-block-frames":
            phone_block_frames = int(next(it))
        elif a == "--phone-block-pause-ms":
            phone_block_pause_ms = int(next(it))
        else:
            positional.append(a)
    if len(positional) < 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    address, pattern, minutes = positional[0], positional[1], float(positional[2])
    asyncio.run(_soak(address, pattern, minutes, gap_ms=gap_ms, block=block,
                      pause_ms=pause_ms, log_path=log_path, phone_pacing=phone_pacing,
                      phone_block_frames=phone_block_frames,
                      phone_block_pause_ms=phone_block_pause_ms))


async def _raw_bytes(address: str, *, segments: list[str], stream: str | None, repeat: int | None,
                     chunk: int, delay_ms: float | None, delays_ms: list[float] | None,
                     read_ms: int, response: bool, allow_incomplete: bool, confirm: bool,
                     log_path: str | None, ping_after_s: float = 10.0,
                     phone_pacing: bool = False, block_frames: int = 0,
                     block_pause_ms: float = 0.0) -> None:
    """F269's bounded raw-byte helper: CLI glue only, see `brx_mcp/rawbytes.py` for the planning,
    validation and execution. Builds the plan and prints it BEFORE connecting (the same "print, then
    act" order `_soak` uses), so a refused/over-bound plan never opens a BLE link at all."""
    from pathlib import Path

    from . import storage
    from .rawbytes import (RawPlan, RawWrite, plan_from_segments, plan_from_stream, plan_phone_paced,
                           repeat_stream, validate_plan)

    if phone_pacing and (stream is None or segments or delay_ms or delays_ms is not None or chunk != 20):
        # It claims to reproduce the phone, so nothing may silently change what the phone would do.
        print("raw-bytes: --phone-pacing needs --stream, the phone's fixed 20-byte chunk, and no "
              "--segment, --delay-ms or --delays-ms", file=sys.stderr)
        sys.exit(2)
    if (block_frames or block_pause_ms) and not phone_pacing:
        print("raw-bytes: --block-frames/--block-pause-ms only apply with --phone-pacing", file=sys.stderr)
        sys.exit(2)
    if stream is not None and phone_pacing:
        plan = plan_phone_paced(repeat_stream(stream, repeat or 0),
                                block_frames=block_frames, block_pause_ms=block_pause_ms)
    elif stream is not None:
        payload = repeat_stream(stream, repeat or 0)
        plan = plan_from_stream(payload, chunk_size=chunk)
        if delay_ms:   # a deliberately paced stream, not the default zero-gap replay
            writes = [RawWrite(w.data, delay_ms) for w in plan.writes[:-1]]
            writes.append(plan.writes[-1])
            plan = RawPlan(writes=writes)
    else:
        gaps: float | list[float] = delays_ms if delays_ms is not None else (delay_ms or 0.0)
        plan = plan_from_segments(segments, gaps)

    warnings = validate_plan(plan, max_chunk=chunk, allow_incomplete=allow_incomplete, confirm=confirm)
    print(f"# raw-bytes: {len(plan.writes)} write(s), {plan.total_bytes} B total, "
          f"{plan.total_delay_ms:.0f} ms total delay", file=sys.stderr)
    for w in warnings:
        print(f"# warning: {w}", file=sys.stderr)

    if log_path:
        path = Path(log_path)
    else:
        storage.ensure_dirs()
        label = f"rawbytes-{address.replace(':', '')}-{int(time.time())}"
        path = storage.capture_path(label)
    print(f"# logging to {path}", file=sys.stderr)

    # deferred past validation/printing: `.ble` needs `bleak` (Windows-Python-only, CLAUDE.md), and a
    # refused or over-bound plan should fail before a BLE link is ever opened.
    from .ble import ConnectionManager
    from .rawbytes import write_raw

    mgr = ConnectionManager()
    await mgr.connect(address, "rawbytes")
    session = mgr.sessions.get("rawbytes")
    if session is not None:
        session.log_file = path
        session.log_label = "raw-bytes"
    try:
        result = await write_raw(mgr, "rawbytes", plan, response=response, read_ms=read_ms,
                                 max_chunk=chunk, allow_incomplete=allow_incomplete, confirm=confirm,
                                 ping_after_s=ping_after_s,
                                 on_read_open=lambda: print(
                                     f"# plan written: read window open for {read_ms} ms -- FIRE NOW if the step says so",
                                     file=sys.stderr, flush=True))
    except BaseException:
        print("# stopped mid-plan: the gun's parser may hold a partial frame. Send '$*' before the "
              "next real frame; the session log has every write that completed.", file=sys.stderr)
        raise
    finally:
        await mgr.disconnect("rawbytes")

    for w in result.writes:
        print(f"  [{w.t_start_ms:9.1f}..{w.t_done_ms:9.1f} ms] #{w.index:<3} {w.n_bytes:2d}B  {w.text}")
    counts = ", ".join(f"{k}={v}" for k, v in sorted(result.reply_counts.items())) or "(none)"
    print(f"\nreply counts: {counts}")
    after = ", ".join(f"{k}={v}" for k, v in sorted(result.after_counts.items())) or "(none)"
    print(f"after the last write: {after}")
    for name in ("ALCD", "HP"):
        if name in result.last_frames:
            print(f"last {name} after the last write: {result.last_frames[name]}")
    if result.pong_after is not None:
        print("liveness: $PONG after the plan" if result.pong_after else
              f"liveness: NO $PONG within {ping_after_s:.0f} s of a $PING -- a LOCK-UP if a power "
              "cycle is needed to recover (bench-screamers definitions)")
    for w in result.warnings:
        print(f"# warning: {w}", file=sys.stderr)


def _dispatch_raw_bytes(rest: list[str]) -> None:
    segments: list[str] = []
    stream: str | None = None
    repeat: int | None = None
    chunk = 20
    delay_ms: float | None = None
    delays_ms: list[float] | None = None
    read_ms = 2000
    with_response = False
    allow_incomplete = False
    confirm = False
    ping_after_s = 10.0
    phone_pacing = False
    block_frames, block_pause_ms = 0, 0.0
    log_path: str | None = None
    positional: list[str] = []
    it = iter(rest)
    for a in it:
        if a == "--no-ping-after":
            ping_after_s = 0.0
        elif a == "--phone-pacing":
            phone_pacing = True
        elif a == "--block-frames":
            block_frames = int(next(it))
        elif a == "--block-pause-ms":
            block_pause_ms = float(next(it))
        elif a == "--segment":
            segments.append(next(it))
        elif a == "--stream":
            stream = next(it)
        elif a == "--repeat":
            repeat = int(next(it))
        elif a == "--chunk":
            chunk = int(next(it))
        elif a == "--delay-ms":
            delay_ms = float(next(it))
        elif a == "--delays-ms":
            delays_ms = [float(x) for x in next(it).split(",")]
        elif a == "--read-ms":
            read_ms = int(next(it))
        elif a == "--with-response":
            with_response = True
        elif a == "--allow-incomplete":
            allow_incomplete = True
        elif a == "--confirm":
            confirm = True
        elif a == "--log":
            log_path = next(it)
        elif a.startswith("--"):
            # An older or mistyped flag must not be dropped: an ignored --phone-pacing would run a
            # "paced" control at zero gap and nothing would say so.
            print(f"raw-bytes: unknown option {a}", file=sys.stderr)
            sys.exit(2)
        else:
            positional.append(a)
    if len(positional) != 1 or (not segments and stream is None):
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    if segments and stream is not None:
        # Doc-rot 2026-09-23: both used to be accepted and --stream silently won.
        print("raw-bytes: use --segment or --stream, not both", file=sys.stderr)
        sys.exit(2)
    address = positional[0]
    asyncio.run(_raw_bytes(address, segments=segments, stream=stream, repeat=repeat, chunk=chunk,
                           delay_ms=delay_ms, delays_ms=delays_ms, read_ms=read_ms,
                           response=with_response, allow_incomplete=allow_incomplete,
                           confirm=confirm, log_path=log_path, ping_after_s=ping_after_s,
                           phone_pacing=phone_pacing, block_frames=block_frames,
                           block_pause_ms=block_pause_ms))


async def _connect_metrics(address: str, runs: int, *, cold: str = "manual", warm_off_s: float = 10.0,
                           hold_s: float = 30.0, log_path: str | None = None) -> None:
    """P0 BLE setup-reliability bench run (docs/FOLLOWUPS.md F297). CLI glue only: pick a log path
    (the same captures/ location `soak`/`session_log` already write under), connect with the
    existing BLE code, run, print the summary. See `brx_mcp/connmetrics/runner.py` for the run loop."""
    from pathlib import Path

    from . import storage
    from .ble import ConnectionManager
    from .connmetrics.runner import run_connect_metrics

    if log_path:
        path = Path(log_path)
    else:
        storage.ensure_dirs()
        label = f"connect-metrics-{address.replace(':', '')}-{int(time.time())}"
        path = storage.capture_path(label)
    print(f"# connect-metrics: {address}, {runs} run(s), cold={cold}, logging to {path}",
          file=sys.stderr)

    mgr = ConnectionManager()
    summary = await run_connect_metrics(mgr, address, runs, cold=cold, warm_off_s=warm_off_s,
                                        hold_s=hold_s, log_path=path, out=sys.stderr)
    print("\n" + summary.render())


def _dispatch_connect_metrics(rest: list[str]) -> None:
    runs, cold, warm_off_s, hold_s, log_path = 10, "manual", 10.0, 30.0, None
    positional: list[str] = []
    it = iter(rest)
    for a in it:
        if a == "--runs":
            runs = int(next(it))
        elif a == "--cold":
            cold = next(it)
        elif a == "--warm-off-s":
            warm_off_s = float(next(it))
        elif a == "--hold-s":
            hold_s = float(next(it))
        elif a == "--log":
            log_path = next(it)
        else:
            positional.append(a)
    if len(positional) < 1:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    if cold not in ("manual", "warm"):
        print(f"--cold must be 'manual' or 'warm', got {cold!r}\n", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    address = positional[0]
    asyncio.run(_connect_metrics(address, runs, cold=cold, warm_off_s=warm_off_s, hold_s=hold_s,
                                 log_path=log_path))


HELP_WORDS = ("--help", "-h", "help")
OWN_PARSERS = ("ir-emit", "stage")       # argparse owns their `--help`
# Commands parsed by hand whose arguments are addresses, numbers and words, never options: an option
# here is a typo, and it would otherwise be taken for a gun address (F539).
# `rename` and `enroll` are left out: a gun name may start with "-".
NO_OPTIONS = ("identify", "listen", "probe", "startgame", "deathmatch", "arena", "fieldstart",
              "fieldresults", "diag", "diagnose", "fleet", "play", "diag-game", "reset")


def _is_option(a: str) -> bool:
    """A word that starts with "-" and is not a number (a negative number passes)."""
    return a.startswith("-") and len(a) > 1 and not re.fullmatch(r"-\d+(\.\d+)?", a)


def main() -> None:
    # The Windows console defaults to cp1252, which raises UnicodeEncodeError on the
    # emoji/arrows in game output (crashed a live game mid-score). Force UTF-8 with
    # graceful fallback (errors="replace" → no glyph can EVER kill a command) and
    # line buffering so live game/scoreboard output streams in real time.
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:  # noqa: BLE001 — non-reconfigurable streams on some platforms
                pass
    args = sys.argv[1:]
    if not args:
        from .server import main as run_server
        run_server()
        return
    cmd = args[0]
    if cmd in HELP_WORDS or (cmd not in OWN_PARSERS and any(a in HELP_WORDS[:2] for a in args[1:])):
        print(__doc__)                    # F539: `--help` used to reach the address slot and connect
        return
    try:
        _dispatch(cmd, args)
    except KeyboardInterrupt:
        # F539: a real Ctrl-C. asyncio.run has already cancelled the game, whose `finally` sent the
        # teardown; the traceback after it told the operator nothing. A stray CancelledError is a bug
        # and keeps its traceback.
        print("interrupted (Ctrl-C)", file=sys.stderr)
        for addr in sorted(_ENDING):
            _warn_unfinished_end(addr)
        sys.exit(130)
    except ValueError as e:
        print(f"bad numeric argument: {e}\n", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        sys.exit(2)


def _extraction_sim() -> None:
    """Play a scripted Extraction match against the pure rules engine — no BLE.

    Demonstrates the full genre loop (loot → loud channel → drop-on-death →
    steal the loot → extract → win) so the mode can be seen working before any
    hardware exists. See docs/extraction-design.md and brx_mcp/modes/.
    """
    from .modes.extraction import (Bank, Callout, ChannelReset, ChannelStarted,
                                   Extracted, ExtractionConfig, ExtractionGame,
                                   GameOver, LootDropped, SendFrame)

    def render(actions: list) -> None:
        for a in actions:
            if isinstance(a, Callout):
                who = "FIELD" if a.scope == "all" else a.scope
                print(f"      📢 [{who}] {a.text}")
            elif isinstance(a, ChannelStarted):
                print(f"      ⏳ {a.player_id} begins extracting at {a.zone}")
            elif isinstance(a, ChannelReset):
                print(f"      ✖  {a.player_id}'s channel reset ({a.reason})")
            elif isinstance(a, LootDropped):
                print(f"      💰 {a.from_player} dropped {a.value} loot "
                      f"(token #{a.drop_id}, policy={a.by})")
            elif isinstance(a, Extracted):
                print(f"      ✅ {a.player_id} EXTRACTED with {a.value} loot")
            elif isinstance(a, Bank):
                print(f"      🏦 {a.player_id} banked {a.value} (total {a.total})")
            elif isinstance(a, SendFrame):
                print(f"      ->  boost to {a.player_id}: {a.frame}")
            elif isinstance(a, GameOver):
                print(f"      🏆 GAME OVER — {a.winner} wins with {a.total}")

    cfg = ExtractionConfig(channel_s=45.0, win_target=100,
                           extract_removes_player=False, loot_per_kill=10)
    g = ExtractionGame(["red", "blue"], cfg)
    print("\n=== Extraction sim: red vs blue, channel 45s, first to 100 banked ===\n")

    print("t=0   red loots a crate (+60), blue loots (+30)")
    render(g.loot_pickup("red", 60)); render(g.loot_pickup("blue", 30))

    print("t=5   red reaches extraction point Alpha and summons it (LOUD)")
    render(g.enter_zone("red", "Alpha", now=5.0))

    print("t=25  blue hears the callout, hunts red down mid-channel")
    render(g.on_death("red", killer_id="blue", now=25.0))
    print(f"      (blue now carries {g.carried('blue')}: 30 looted + 10 kill; red's 60 drops as a token)")

    print("t=30  blue grabs red's dropped token and runs for extraction Bravo")
    # find the dropped token id
    drop_id = next(iter(g.dropped))
    render(g.pickup_dropped("blue", drop_id))
    print(f"      (blue carries {g.carried('blue')})")
    render(g.enter_zone("blue", "Bravo", now=30.0))

    print("t=40  red respawns (empty-handed)")
    render(g.respawn("red"))

    print("t=75  blue holds Bravo for the full 45s -> extracts")
    render(g.tick(now=75.0))

    print(f"\nFinal: red banked {g.banked('red')}, blue banked {g.banked('blue')}, "
          f"game over={g.over}\n")


async def _diag_game(address: str, extra_caps: list[str]) -> None:
    """Run the structured diagnostic game and print + save the scorecard."""
    import json
    from .diag import CATALOG, Capability
    from .diag.runner import run_game
    from .storage import home_dir  # ~/.brx-mcp, unless BRX_MCP_HOME redirects it

    caps = {Capability.BLE, Capability.HUMAN}  # a person drives it by default
    if "2guns" in extra_caps:
        caps.add(Capability.TWO_GUNS)
    if "ir" in extra_caps:
        caps.add(Capability.IR)
    print(f"capabilities: {sorted(c.value for c in caps)}", file=sys.stderr)

    report = await run_game(address, CATALOG, caps)
    print(report.scorecard())
    try:
        d = home_dir() / "diag-reports"
        d.mkdir(parents=True, exist_ok=True)
        # no timestamp helper here (Date.now-free); name by target + seq count
        path = d / f"diag-{address.replace(':', '')}.json"
        path.write_text(json.dumps(report.to_dict(), indent=2))
        print(f"\nsaved: {path}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"(report not saved: {e})", file=sys.stderr)


def _ir_capture(port: str | None, seconds: float) -> None:
    """Capture BRX IR frames from the ESP32 bridge and print + diff them."""
    from .irbridge import IRBridge, diff_bits
    br = IRBridge(port)
    print(f"# capturing on {br.port} for {seconds:.0f}s — fire a gun / grenade at the "
          f"receiver ...", file=sys.stderr)
    frames = br.capture(seconds)
    br.close()
    if not frames:
        print("no frames — check wiring (VS1838B OUT->GPIO4), aim, and that a gun fired.")
        return
    for f in frames:
        line = (f"frame {f.index}: {f.to_dict()['nbits']} bits  {f.bits}"
                f"{'  [OVERFLOW]' if f.overflow else ''}")
        s = f.shot()                      # field-decode (brx-ir-protocol.md)
        if s["complete"]:
            line += (f"  ->  player={s['player']} team={s['team']} dmg={s['damage']}"
                     f" proto={s['proto']} subtype={s['subtype']} crit={s['crit']}"
                     f" parity={'ok' if s['parity_valid'] else 'BAD'}")
        print(line)
    # diff consecutive distinct bit strings — surfaces type/team/mode fields
    seen = [f.bits for f in frames if f.bits]
    uniq = sorted(set(seen))
    if len(uniq) > 1:
        print("\n# distinct words:")
        for b in uniq:
            print(f"  {b}")
        print(f"\n# diff {uniq[0]} vs {uniq[1]}:\n  {diff_bits(uniq[0], uniq[1])}")


def _usb_query(port: str | None) -> None:
    """Read a cabled tagger's device record over USB (B7) + save a local backup."""
    from .usbconsole import UsbConsole, save_backup, add_to_inventory
    con = UsbConsole(port)
    print(f"# QUERY on {con.port} ...", file=sys.stderr)
    rec = con.query()
    con.close()
    if not rec.get("raw"):
        print("no response — is it the tagger's Teensy CDC port? try another COM/tty.")
        return
    fields = {k: v for k, v in rec.items() if k not in ("raw",)}
    _print(fields)
    path = save_backup(rec)
    if path:
        print(f"\n# backup saved: {path}", file=sys.stderr)
    add_to_inventory(rec)          # accumulate into the armory inventory


def _sounds(query: str, addr: str | None) -> None:
    """Search the derived on-gun catalog (data/sound_catalog.json) and optionally play the matches.

    2026-09-03: every one of the 2477 sounds on a v4.32 tagger has a category and, for voices, a
    transcript. `category:voice:medal` lists a category; anything else is matched as words against
    transcript + description + speaker. With an address the matches are $PLAYed on that gun ~3 s
    apart, announced by id, so an operator can audition a shortlist without typing ids.
    """
    from .sounds import catalog_path
    data = json.load(open(catalog_path()))["sounds"]
    q = query.strip()
    if q.lower().startswith("ids:"):
        want = [w.strip().upper() for w in q.split(":", 1)[1].split(",") if w.strip()]
        by = {e["id"]: e for e in data}
        hits = [by[w] for w in want if w in by]
    elif q.lower().startswith("category:"):
        want = q.split(":", 1)[1].lower()
        hits = [e for e in data if e["category"].lower().startswith(want)]
    else:
        words = [w for w in re.findall(r"[a-z0-9']+", q.lower()) if w]
        def hay(e):
            return " ".join([e.get("transcript", ""), e.get("description", ""), e.get("speaker", ""),
                             e["category"], e["id"]]).lower()
        hits = [e for e in data if all(w in hay(e) for w in words)]
    hits = [e for e in hits if e.get("on_gun")]
    print(f"# {len(hits)} on-gun match(es) for {q!r}", file=sys.stderr)
    for e in hits[:200]:
        words = e.get("transcript") or e["description"]
        print(f"{e['id']:6s} {e['duration_s']:5.2f}s  {e['category']:24s} {e.get('speaker', ''):28s} {words[:70]}")
    if addr and hits:
        audit = "--audit" in sys.argv
        out_path = None
        if audit:
            import os
            # expanduser("~") ignored BRX_MCP_HOME outright, so a test or a --demo run wrote its
            # audit into the operator's REAL data directory.
            from .storage import home_dir
            out_path = str(home_dir() / "sound-audit.jsonl")
            print("\nAUDIT MODE: each sound prints its label, then plays. Then type + Enter:\n"
                  "  [Enter] = label is right     x = label is wrong (it asks what you heard)\n"
                  "  any other text = CONTEXT for this sound (what it is used for / what it evokes), label kept\n"
                  "  r = replay     q = quit\n"
                  f"  verdicts -> {out_path}\n", flush=True)

        async def _play():
            from .ble import ConnectionManager
            mgr = ConnectionManager()
            await mgr.connect(addr, "s")
            try:
                for n, e in enumerate(hits[:60], start=1):
                    label = e.get("transcript") or e["description"]
                    while True:
                        print(f"\n[{n}/{min(len(hits), 60)}] ▶ {e['id']}  ({e['category']}, {e['duration_s']:.1f}s)\n"
                              f"      expected: {label}", flush=True)
                        await mgr.send("s", f"$PLAY,{e['id']},4,6,,,,,*", reply_window_ms=0)
                        if not audit:
                            await asyncio.sleep(max(1.0, min(e["duration_s"], 8.0)) + 1.5)
                            break
                        raw = input("      [Enter ok / x wrong / r replay / q quit / or type context]: ").strip()
                        ans = raw.lower()
                        if ans == "r":
                            continue
                        if ans == "q":
                            return
                        wrong = ans == "x" or ans.startswith("x ")
                        note = raw[1:].strip() if wrong else raw
                        if wrong and not note:
                            note = input("      what did you actually hear? ").strip()
                        if out_path is not None:   # always true here: reaching this line means audit was True
                            with open(out_path, "a") as f:
                                f.write(json.dumps({"id": e["id"], "expected": label, "category": e["category"],
                                                    "ok": not wrong, "heard": note,
                                                    "t": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n")
                        break
            finally:
                await mgr.disconnect("s")
        asyncio.run(_play())


def _armory() -> None:
    """Armory inventory sweep: QUERY the cabled tagger (if one is), then print the
    accumulated tagger↔headset identity table. Cable each tagger in turn + re-run."""
    from .usbconsole import (find_tagger_port, pyserial_missing, UsbConsole, save_backup, add_to_inventory, load_inventory,
                             InventoryCorrupt)
    port = find_tagger_port()
    if port:
        try:
            con = UsbConsole(port)
            rec = con.query()
            con.close()
            if rec.get("raw"):
                save_backup(rec)
                add_to_inventory(rec)
                print(f"# added {rec.get('serial_head_pin')} (from {port})", file=sys.stderr)
        except InventoryCorrupt as e:
            print(f"# {e}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"# QUERY on {port} failed: {type(e).__name__}: {e}", file=sys.stderr)
    else:
        print(f"# {pyserial_missing() or 'no tagger cabled (USB Teensy VID 16C0)'} — showing the inventory; "
              "scanning BLE to bind/reconfirm addresses.", file=sys.stderr)

    # BLE scan → correlate: bind ble_address + confirm names (also the post-rename
    # reconfirm step). Uniquely-named guns bind automatically.
    try:
        from .usbconsole import correlate
        from .ble import ConnectionManager
        scan = asyncio.run(ConnectionManager().scan(8))
        named = [d for d in scan if d.get("name")]
        bound = correlate([{"name": d["name"], "address": d["address"]} for d in named])
        print(f"# BLE correlate: {len(named)} named device(s) seen, {len(bound)} newly bound",
              file=sys.stderr)
        for serial, addr in bound:
            print(f"# confirmed {serial} <-> {addr}", file=sys.stderr)
    except InventoryCorrupt as e:
        print(f"# {e}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001 — no BLE here is fine; just skip correlation
        print(f"# (skipped BLE correlate: {type(e).__name__})", file=sys.stderr)

    try:
        inv = load_inventory()
    except InventoryCorrupt as e:
        print(f"# {e}", file=sys.stderr)
        return
    if not inv:
        print("armory inventory empty — cable a tagger and re-run `armory`.")
        return
    print(f"\n=== ARMORY INVENTORY ({len(inv)} tagger(s)) ===")
    hdr = (f"{'HEADSET PIN':12} {'GUN NAME':12} {'PID':>3} {'HEADSET':8} {'HEAD V':>6} "
           f"{'GUN V':>6} {'PCB':>3} {'LINK':4} {'BLE ADDRESS':18} {'MAP':4}")
    print(hdr); print("-" * len(hdr))
    for pin, r in sorted(inv.items()):
        # ASCII-only (Windows console is cp1252 — no unicode ticks)
        print(f"{pin:12} {str(r.get('gun_name') or '?'):12} {str(r.get('player_id')):>3} "
              f"{str(r.get('headset_version') or '?'):8} {str(r.get('head_volts') or '?'):>6} "
              f"{str(r.get('gun_volts') or '?'):>6} {str(r.get('pcb') or '?'):>3} "
              f"{'yes' if r.get('headset_linked') else 'no':4} "
              f"{str(r.get('ble_address') or '-'):18} "
              f"{'ok' if r.get('name_confirmed') else 'pend':4}")


def _ir_range(port: str | None, seconds: float, expected: int | None) -> None:
    """One walk-back station: capture a window, report the range reading. Stand at
    a tape distance, fire `expected` shots during the window, read the hit-rates."""
    from .irbridge import IRBridge, range_stats
    br = IRBridge(port)
    hint = f", fire ~{expected} shots" if expected else ""
    print(f"# range sample on {br.port} for {seconds:.0f}s{hint} at this distance ...",
          file=sys.stderr)
    frames = br.capture(seconds)
    br.close()
    s = range_stats(frames, expected)
    dr = f"{s['decode_rate']*100:.0f}%"
    line = (f"detected {s['detected']}  decoded {s['decoded']} ({dr} clean)  "
            f"overflow {s['overflow']}  patterns {s['unique_patterns']}")
    if expected:
        line += f"  |  {s['detected']}/{expected} shots reached ({s['detect_rate']*100:.0f}%)"
    print(line)
    if s["detected"] == 0:
        print("-> nothing received — past effective range, mis-aimed, or wiring/aim off.")
    elif s["decode_rate"] < 0.5:
        print("-> marginal: bursts arrive but rarely decode clean — near the edge of range.")


def _ir_emit(bits: str, port: str | None, repeat: int, wait: bool = False, gap_ms: int | None = None) -> None:
    """Emit one IR frame `repeat` times via the ESP32 bridge.

    `IRBridge.emit` sends `TXN <repeat> <bits>` and returns as soon as the firmware
    acks the command — the board then keeps transmitting on its own for roughly
    0.15 s per repeat (measured 2026-09-11: a repeat=1000 flood ran ~2 minutes after
    the CLI call had already returned, and a re-spawned victim gun died again 90 ms
    later because the emitter, not the gun, was still live). Print the estimate
    up front so that is never a surprise, and offer `--wait` to block until it is
    actually over.
    """
    from .irbridge import GAP_MAX_MS, WORD_MS, IRBridge
    if gap_ms is not None and not (0 <= gap_ms <= GAP_MAX_MS):
        raise SystemExit(f"--gap must be 0-{GAP_MAX_MS} ms, got {gap_ms}")
    # F321: with a gap the board skips its LED hold, so words start (word + gap) apart
    est_s = repeat * (0.15 if gap_ms is None else (WORD_MS + gap_ms) / 1000)
    if repeat > 1:
        print(f"# repeat={repeat} -> estimated run time ~{est_s:.0f} s "
              "(this command returns immediately; the board keeps transmitting "
              "after that — use --wait or watch board A before believing it's done)",
              file=sys.stderr)
    br = IRBridge(port)
    print(f"# emitting {bits!r} ×{repeat} on {br.port}" + (f", gap {gap_ms} ms" if gap_ms is not None else ""), file=sys.stderr)
    ack = br.emit(bits, repeat) if gap_ms is None else br.emit(bits, repeat, gap_ms=gap_ms)
    print(ack)
    br.close()
    # F538: the SENT line echoes the word length the board actually sent. An ir_emit.ino older than the TXN gap
    # reads the gap as more bits ("bits=29" for a 25-bit word), and a gun ignores that garbled word.
    lines = ack.split(" | ")
    rejected = next((ln for ln in lines if ln.startswith("ERR")), None)
    if rejected:
        print(f"# ERROR: the board refused the command ({rejected}); nothing was sent.", file=sys.stderr)
        raise SystemExit(2)
    sent_line = next((ln for ln in lines if ln.startswith("SENT")), None)
    sent = re.search(r"\bbits=(\d+)", sent_line) if sent_line else None
    if sent and int(sent.group(1)) != len(bits):
        print(f"# ERROR: the board sent a {sent.group(1)}-bit word, not the {len(bits)}-bit word asked for"
              + (": it runs an older ir_emit.ino, which reads the gap as more bits" if gap_ms is not None else "")
              + ". A gun ignores that word. Reflash the emitter board (Tony) from hardware/esp32-ir-bridge/ir_emit.ino.",
              file=sys.stderr)
        raise SystemExit(2)
    if not sent_line:
        # the board acks only after its last word, and the bridge stops reading at ACK_READ_MAX_S
        print("# no ack yet: the run outlasts the ack read, so the board's word length is unchecked. "
              "Check the firmware with one word first (repeat 1).", file=sys.stderr)
    elif gap_ms is not None and "gap=" not in sent_line:
        print("# WARNING: the board did not echo gap= -- it runs an older ir_emit.ino, which reads the gap as more bits. "
              "Reflash the emitter board (Tony) before trusting this run.", file=sys.stderr)
    if wait and sent_line:
        # the SENT line comes after the last word, so the run is already over
        print("# emitter done", file=sys.stderr)
        return
    if wait:
        sleep_s = est_s + 1
        print(f"# --wait: sleeping {sleep_s:.0f} s for the emitter to finish...",
              file=sys.stderr)
        time.sleep(sleep_s)
        print("# emitter done", file=sys.stderr)


def _build_config(mode: str, kvs: list[str]):
    """Build a GameConfig from `mode` + key=value overrides (volume=90 outdoor=1 hp=99
    primary=charge respawns=3 game_time_s=180 kid_mode=1 leds=0 ...)."""
    from .gameconfig import GameConfig
    import dataclasses
    cfg = GameConfig(mode=mode)
    fields = {f.name: f.type for f in dataclasses.fields(GameConfig)}
    for kv in kvs:
        if "=" not in kv:
            continue
        k, v = kv.split("=", 1)
        if k not in fields:
            print(f"(ignoring unknown setting {k!r})", file=sys.stderr)
            continue
        cur = getattr(cfg, k)
        if isinstance(cur, bool):
            val = v not in ("0", "false", "False", "no", "off")
        elif isinstance(cur, float):
            val = float(v)
        elif isinstance(cur, int) or (cur is None and k in ("respawns", "game_time_s")):
            val = int(v)
        else:
            val = v
        setattr(cfg, k, val)
    return cfg


# -- game-sim event factories (parsed-frame shapes the engines consume) ------ #
def _hir(team, wire=1):
    # token 3 = shooter wire id. NOT 0: A5.1 reserves wire 0 for "no identity" and the
    # engines now refuse to credit it, so a 0 here would sim a game nobody can score.
    return {"command": "HIR", "tokens": ["HIR", "0", "0", str(wire), str(team), "9", "0", "3"]}


def _death():
    return {"command": "HP", "tokens": ["HP", "0", "0", "0"]}


def _sim_plan(mode: str):
    """Return (players, config-overrides, steps) for a mode. A step is
    (pid_or_None, event_or_None, dt); pid=None → just advance the clock/tick."""
    def ev(cmd, *toks):
        return {"command": cmd, "tokens": [cmd, *[str(t) for t in toks]]}

    # dt = seconds to advance BEFORE this step's event+tick.
    if mode == "infection":
        return ({"h1": 1, "h2": 1, "z": 2}, ["respawn_s=5"],
                [("h1", _hir(2), 1), ("h1", _death(), 1),      # z infects h1
                 ("h2", _hir(2), 1), ("h2", _death(), 1)])     # z infects h2 → last human
    if mode in ("tdm", "ffa", "lms"):
        ov = ["respawn_s=5", "frag_limit=2"] if mode != "lms" else ["respawn_s=5", "respawns=1"]
        return ({"red": 1, "blue": 2}, ov,
                [("red", _hir(2), 1), ("red", _death(), 1),    # @1-2 blue tags red (down)
                 ("blue", _hir(1), 1), ("blue", _death(), 1),  # @3-4 red tags blue (down)
                 (None, None, 6),                              # @10 both respawn
                 ("red", _hir(2), 1), ("red", _death(), 1)])   # @11-12 blue tags red → limit
    if mode in ("cs", "bomb"):
        return ({"red": 1, "blue": 2}, ["detonation_s=8"],
                [("A", ev("PLANT", "A"), 1),                   # @1 attackers plant site A
                 (None, None, 5),                              # @6 countdown ticking…
                 (None, None, 5)])                             # @11 detonates → attackers win
    if mode in ("domination", "koth"):
        # blue on $TID 3, NOT 2 — team 2 is what a neutral grenade hill broadcasts (F82), and
        # DominationEngine refuses a roster that uses it.
        return ({"red": 1, "blue": 3}, ["control_points=2", "score_target=8", "game_time_s=0"],
                [("A", ev("CAPTURE", "A", 1), 1),              # @1 red takes A
                 ("B", ev("CAPTURE", "B", 1), 1),              # @2 red takes B → 2 pt/s
                 (None, None, 10)])                            # @12 holds both → hits target
    if mode == "ctf":
        return ({"red": 1, "blue": 2}, ["cap_target=2"],
                [("st", ev("GRAB", "flag2", 1), 1), ("st", ev("CAP", 1), 1),
                 ("st", ev("GRAB", "flag2", 1), 1), ("st", ev("CAP", 1), 1)])  # 2 caps → win
    if mode == "extraction":
        return ({"red": 1, "blue": 2}, ["channel_s=10", "win_target=15"],
                [("red", ev("LOOT", 15), 1),                   # @1 red grabs loot
                 ("red", ev("ZONE", "Alpha"), 1),              # @2 summons extraction (LOUD)
                 (None, None, 12)])                            # @14 holds 10s → extracts → win
    raise ValueError(f"unknown sim mode {mode!r}")


def _game_sim(mode: str) -> dict:
    """Narrated M0 game against a fake sender + scripted events — no BLE.
    Covers every mode: tdm ffa infection lms cs domination koth ctf extraction."""
    import asyncio
    from .modes import GameDriver

    async def sender(pid, frame):
        pass

    players, overrides, steps = _sim_plan(mode)
    cfg = _build_config(mode, overrides)
    # engine-fed players only (station node ids like "A"/"st" aren't guns)
    drv = GameDriver(cfg, players, sender)

    async def run():
        print(f"\n=== game-sim: {mode} ===  players={players}  ({cfg.summary()})")
        await drv.setup()
        t = 0.0
        for pid, event, dt in steps:
            t += dt                                   # advance the clock, THEN act+tick
            if event is not None:
                await drv.execute(drv.feed(pid, event, now=t))
            await drv.execute(drv.tick(now=t))
            if drv.over:
                break
        snap = drv.snapshot()
        print(f"\nsnapshot: {snap}")
        return snap

    return asyncio.run(run())


async def _enroll(name: str | None) -> None:
    """Isolation enroll (for identical guns): power ON only the gun being enrolled,
    cable it. Reads its serial over USB, scans BLE — the single tagger visible IS this
    gun — binds serial↔address with certainty, and (optionally) renames it. No
    name-matching needed, so it works even for indistinguishable stock guns."""
    from .usbconsole import UsbConsole, save_backup, add_to_inventory, bind_address, advert_tail
    from .ble import ConnectionManager
    nm = (name or "").strip()          # `_rename` cleans it: it drops the gun's own tail first, then cuts the length
    # 1. USB identity
    try:
        con = UsbConsole()
    except Exception as e:  # noqa: BLE001
        print(f"# cannot read a tagger over USB: {e}", file=sys.stderr); raise SystemExit(1) from None
    rec = con.query(); con.close()
    serial = rec.get("serial_head_pin")
    if not serial:
        print("# no serial over USB — recable and retry", file=sys.stderr); raise SystemExit(1)
    save_backup(rec); add_to_inventory(rec)
    print(f"# USB identity: {serial}  (headset sticker should read {serial})", file=sys.stderr)
    # 2. isolate on BLE — exactly one tagger must be powered
    scan = await ConnectionManager().scan(8)
    brx = [d for d in scan if d.get("has_uart_service")]
    if len(brx) != 1:
        names = ", ".join(f"{d['name'] or '?'}" for d in brx)
        print(f"# found {len(brx)} tagger(s) on BLE [{names}] — power ON ONLY the gun you're "
              f"enrolling (all others OFF), then re-run. {serial}'s USB identity is saved.",
              file=sys.stderr)
        raise SystemExit(1)
    address = brx[0]["address"]
    print(f"# BLE isolated: {serial} <-> {address} (advert {brx[0]['name']!r})", file=sys.stderr)
    # 3. rename over BLE (optional) — mark pending; the bind below confirms it
    sent = await _rename(address, nm, advert_tail(brx[0]["name"])) if nm else None      # may differ: the gun's own '-3D4F' is dropped
    # 4. bind with certainty (isolation). A name that never reached the gun stays out of the armory.
    bind_address(serial, address, name=sent, advert=brx[0]["name"])
    if nm and not sent:
        # a link that drops during `$NAME` leaves the answer unknown; `armory` reads the cabled gun's own name
        print(f"\n# NOT RENAMED, as far as we can tell: {serial} is in the armory as '{rec.get('gun_name')}'. The "
              f"reason is above. Power-cycle the gun and run `armory` with the cable in to read its real name.", file=sys.stderr)
        raise SystemExit(1)
    final = sent or rec.get("gun_name")
    print(f"\n# ENROLLED {serial} as '{final}' @ {address}."
          + ("  Power-cycle to refresh its BLE advert." if nm else ""), file=sys.stderr)


def reset_frames() -> list[str]:
    """`reset`'s sequence: revive (`$SPAWN` clears the dead HP state), silence the spawn voice (`$PLAYX,0`),
    `$STOP`+`$CLEAR` to settle to idle, blank the headset LED, then re-send the live `$SIR` table so the gun
    is left hittable (F11, F539). It is a CLI game's end. `reset` is the recovery tool, so a compile
    failure falls back to the fixed end and gameconfig's own table, with a warning."""
    try:
        return arm_plan().end
    except Exception as e:  # noqa: BLE001 — never let the recovery tool depend on the compiler
        from .gameconfig import end_hittable
        print(f"(MC's compile failed, {type(e).__name__}: {e}; using the fixed $SIR table)", file=sys.stderr)
        return end_hittable()


async def _reset(address: str) -> None:
    """Reset a tagger to a clean idle state — including reviving a gun left DEAD at
    game end ($SPAWN clears the dead HP state). Deliberately reuses gameconfig's
    canonical END_SEQUENCE (the same teardown MC ships), then the live $SIR table, as a CLI game ends."""
    from .ble import ConnectionManager
    mgr = ConnectionManager()
    seq = reset_frames()
    try:
        await mgr.connect(address, "rst")
        try:
            _ENDING.add(address)              # a Ctrl-C between its $CLEAR and its $SIR rows leaves it deaf
            for cmd in seq:
                r = await mgr.send("rst", cmd, reply_window_ms=200)
                print(">> " + cmd
                      + "".join(f"\n   << {x['raw']}" for x in r.get('replies_within_window', [])))
            _ENDING.discard(address)
            await asyncio.sleep(0.4)
        finally:
            await mgr.disconnect("rst")
    except Exception as e:  # noqa: BLE001
        print(f"# reset FAILED to reach {address}: {type(e).__name__}: {e}", file=sys.stderr)
        if address in _ENDING:
            _warn_unfinished_end(address)
        return
    print(f"\n# reset {address} to clean idle (revived, quiet, headset dark; pulses its "
          f"team colour, hittable). Same sequence the CLI game teardown uses.", file=sys.stderr)


def _mac_tail(address: str) -> str:
    """The 4 hex characters the GUN appends to its advert, or "" if this is not a MAC.

    ⚠️ macOS gives CoreBluetooth UUIDs, not MACs. Taking the last 4 alphanumerics of a UUID invents
    a "tail" that has nothing to do with the gun, which (a) left this protection inert on the
    match-day machine and (b) silently ate 5 characters off any legitimate name ending in those hex
    digits. Refuse to guess: no MAC, no stripping.
    """
    parts = address.split(":")
    if len(parts) == 6 and all(len(x) == 2 and all(c in "0123456789abcdefABCDEF" for c in x)
                               for x in parts):
        return "".join(parts)[-4:].lower()
    return ""


def name_for_rename(name: str, address: str, tail: str = "") -> tuple[str, bool]:
    """The name to actually put in `$NAME`: tail stripped FIRST, then sanitized/truncated.

    Order matters and getting it wrong is silent. `clean_callsign` truncates to CALLSIGN_MAX, so
    stripping afterwards never matches -- feeding it `ALPHA-3D4F-3D4F` yielded `ALPHA-3D4F-3` and
    wrote that to a real gun on 2026-09-02. Test THIS function, not the two halves.
    """
    from .modes.driver import clean_callsign
    stripped, changed = strip_advert_tail(str(name or "").strip(), address, tail)
    # Truncating to CALLSIGN_MAX can land exactly ON the tail and RE-CREATE it
    # ("ABCDEFG-3d4fZZZZ" -> "ABCDEFG-3d4f"), which is this bug again one layer down and with no
    # NOTE printed because `changed` stayed False. Iterate to a fixed point.
    for _ in range(4):
        once = clean_callsign(stripped)
        again, did = strip_advert_tail(once, address, tail)
        if not did:
            stripped = once
            break
        stripped, changed = again, True
    # strip_advert_tail deliberately refuses to reduce a name to nothing (its own guard),
    # so a name that IS just this gun's tail -- "-3D4F", or bare "3D4F" -- comes back
    # untouched instead of empty. Left alone it gets sent verbatim and the gun's advert
    # becomes "-3D4F-3D4F": the exact doubling bug this whole path exists to prevent, just
    # reached from a typed name instead of a copy-pasted advert. Nothing meaningful
    # survives the tail here, so blank it -- the empty-name guard below refuses to send it.
    tail = (tail or _mac_tail(address)).lower()
    if tail and stripped.lower() in (tail, "-" + tail):
        return "", True
    return clean_callsign(stripped), changed


def strip_advert_tail(name: str, address: str, tail: str = "") -> tuple[str, bool]:
    """Drop the `-<MACtail>` the GUN appends itself, so a re-fed advert name cannot double.

    The gun advertises as `<$NAME>-<last 4 hex of its MAC>`, and `scan` prints exactly that. So the
    obvious operator move -- copy the name you can see and rename with it -- silently produces
    `ALPHA-3D4F-3D4F`, which is what ALPHA was actually called when we found it on 2026-09-02. The
    tail is not part of `$NAME` and never should be sent in one.

    Only a tail that MATCHES THIS ADDRESS is stripped, so a legitimate name ending in hex (say
    `SQUAD-BEEF` on a different gun) survives. Repeats are stripped to a fixed point, which repairs a
    gun that has already been doubled. `tail` = the tail its advert showed: macOS gives no MAC to read it
    from. Returns (name, changed).
    """
    tail = (tail or _mac_tail(address)).lower()
    out = name
    if tail:
        while out.lower().endswith("-" + tail) and len(out) > len(tail) + 1:
            out = out[: -(len(tail) + 1)]
    return out, out != name


async def _rename(address: str, name: str, tail: str = "") -> str | None:
    """Set a tagger's persistent name over BLE via `$NAME` (the app's rename path).
    Mirrors the app ritual ($STOP → $PLAYX,0 → $NAME) — no $PHONE, so the on-gun
    menu isn't locked. Verify with a re-scan / USB QUERY afterwards.
    Returns the name that the gun got, or None when none was sent."""
    from .ble import ConnectionManager
    from .usbconsole import mark_rename, load_inventory
    tail = tail or next((r.get("ble_tail") or "" for r in load_inventory().values() if r.get("ble_address") == address), "")
    nm, stripped = name_for_rename(name, address, tail)
    if not nm:
        print("# empty/invalid name after sanitize -- a name that's only this gun's own "
              "'-<MACtail>' has nothing left once the tail is dropped; pick a real name.",
              file=sys.stderr)
        return None
    if stripped:
        print(f"# NOTE: dropped the '-<MACtail>' the gun appends itself -- sending $NAME,{nm}.\n"
              f"#       (`scan` shows the ADVERT, which is $NAME + the tail; renaming with the\n"
              f"#        advert verbatim is what produced 'ALPHA-3D4F-3D4F'.)", file=sys.stderr)

    # a duplicate name can't be mapped — correlate refuses to bind two guns that
    # share a name. Warn before renaming into a collision.
    dupes = [s for s, r in load_inventory().items()
             if (r.get("gun_name") or "").strip().lower() == nm.lower()
             and r.get("ble_address") != address]
    if dupes:
        print(f"# WARNING: '{nm}' already names armory record(s) {dupes} — duplicate names "
              f"can't be auto-mapped. Pick a unique name.", file=sys.stderr)
    mgr = ConnectionManager()
    try:
        await mgr.connect(address, "rn")
        for cmd in ("$STOP,*", "$PLAYX,0,*", f"$NAME,{nm},*"):
            r = await mgr.send("rn", cmd, reply_window_ms=200)
            print(">> " + cmd
                  + "".join(f"\n   << {x['raw']}" for x in r.get('replies_within_window', [])))
        await asyncio.sleep(0.4)
    except Exception as e:  # noqa: BLE001 — a raw traceback here is useless to the operator
        # if THIS was a repeat rename right after a prior one, the gun is off the air by
        # design (see disconnect() below) — say so instead of dumping a bare Bleak error.
        print(f"# rename FAILED to reach {address}: {type(e).__name__}: {e}\n"
              f"#       if this gun was JUST renamed, this is EXPECTED: a rename knocks it\n"
              f"#       off the air until it's power-cycled. Power-cycle it and retry.",
              file=sys.stderr)
        return None
    finally:
        # the gun goes off the air as soon as it accepts $NAME (bench-confirmed
        # 2026-09-02), so disconnecting from an already-vanished link is the NORMAL
        # outcome of a successful rename, not a failure of it. Don't let it mask a
        # sequence that actually completed, and don't let it skip the armory update.
        try:
            await mgr.disconnect("rn")
        except Exception:  # noqa: BLE001
            pass
    # update the armory map (only if this address is already bound to a record) and
    # mark it unconfirmed — the advert won't match until the gun reboots.
    updated = mark_rename(nm, address=address)
    if updated:
        print(f"\n# RENAMED {address} -> '{nm}'  (armory record {updated}: name pending).",
              file=sys.stderr)
    else:
        print(f"\n# RENAMED {address} -> '{nm}'.  NOTE: no armory record is bound to this "
              f"address yet, so this rename does NOT update the map. USB-QUERY this gun "
              f"(`armory`) after it reboots to enroll it under the new name.", file=sys.stderr)
    print("# NEXT: 1) power-cycle that gun.  2) run `armory` to RECONFIRM -- the advert\n"
          f"#       should come back '{nm}-<MACtail>' and the map is then confirmed.",
          file=sys.stderr)
    return nm


async def _play(mode: str, addresses: list[str], kvs: list[str]) -> None:
    from .modes import run_live
    # a gun token may carry a gamertag as ADDR@Gamertag → push it via $NAME
    addrs: list[str] = []
    callsigns: dict[str, str] = {}
    for tok in addresses:
        addr, sep, tag = tok.rpartition("@")
        if sep and addr:
            addrs.append(addr)
            callsigns[addr] = tag
        else:
            addrs.append(tok)
    cfg = _build_config(mode, kvs)
    print(f"config: {cfg.summary()}", file=sys.stderr)
    if callsigns:
        print(f"callsigns: {callsigns}", file=sys.stderr)
    snap = await run_live(cfg, addrs, callsigns or None)
    _print(snap)


class _IrEmitParser(argparse.ArgumentParser):
    """Exit non-zero with the message in the SystemExit, as the old hand parser did."""

    def error(self, message):
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        self.print_usage(sys.stderr)
        raise SystemExit(f"{self.prog}: error: {message}")


def _ir_bits(text: str) -> str:
    if not re.fullmatch(r"[01]+", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a bit string (only 0 and 1)")
    return text


def _ir_gap(text: str) -> int:
    if not text.isdigit():
        raise argparse.ArgumentTypeError("--gap needs a whole number of milliseconds (0-10000)")
    return int(text)


def _parse_ir_emit(argv: list[str]) -> tuple[str, str | None, int, bool, int | None]:
    """Parse `ir-emit` arguments. F376: argparse owns `--help` and rejects anything
    that is not a 0/1 bit string, so bad input can never reach the transmit path.
    Returns (bits, port, repeat, wait, gap_ms)."""
    ap = _IrEmitParser(
        prog="python -m brx_mcp ir-emit",
        description="Emit one IR frame via the ESP32 bridge. The frame is a bit string of 0 and 1.")
    ap.add_argument("bits", type=_ir_bits, help="the frame, for example 1111000000010000100000010")
    ap.add_argument("extra", nargs="*", help="serial port (for example COM8) and repeat count, in either order")
    ap.add_argument("--gap", type=_ir_gap, default=None, metavar="MS",
                    help="F321: silence after each word, 0-10000 ms")
    ap.add_argument("--wait", action="store_true", help="block until the board has finished transmitting")
    ns = ap.parse_intermixed_args(argv)
    port = ns.extra[0] if ns.extra and not ns.extra[0].isdigit() else None
    repeat = next((int(a) for a in ns.extra if a.isdigit()), 1)
    return ns.bits, port, repeat, ns.wait, ns.gap


ARM_COMMANDS = ("startgame", "deathmatch", "arena", "fieldstart")


def _take_arm_options(args: list[str]) -> tuple[list[str], str, bool]:
    """Strip `--venue outdoor|indoor` (or `--venue=indoor`) and `--friendly-fire` from an arming command's
    arguments. Returns (the remaining args, venue, friendly_fire). A bad venue exits 2."""
    rest: list[str] = []
    venue, friendly_fire = DEFAULT_VENUE, False
    it = iter(args)
    for a in it:
        if a == "--friendly-fire":
            friendly_fire = True
        elif a == "--venue" or a.startswith("--venue="):
            value = a.split("=", 1)[1] if "=" in a else next(it, "")
            try:
                venue = check_venue(value)
            except ValueError as e:
                print(f"{e}\n", file=sys.stderr)
                sys.exit(2)
        else:
            rest.append(a)
    return rest, venue, friendly_fire


def _dispatch(cmd: str, args: list[str]) -> None:
    venue, friendly_fire = DEFAULT_VENUE, False
    if cmd in ARM_COMMANDS:
        args, venue, friendly_fire = _take_arm_options(args)
    if cmd in NO_OPTIONS and (bad := [a for a in args[1:] if _is_option(a)]):
        print(f"unknown option {bad[0]!r} for {cmd}\n", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    if cmd in ARM_COMMANDS:
        print(f"venue: {venue}" + (", friendly fire forced on" if friendly_fire else ""), file=sys.stderr)
    if cmd == "scan":
        asyncio.run(_scan(int(args[1]) if len(args) > 1 else 8))
    elif cmd == "identify" and len(args) > 1:
        asyncio.run(_identify(args[1]))
    elif cmd == "listen" and len(args) > 1:
        asyncio.run(_listen(args[1], int(args[2]) if len(args) > 2 else 60,
                            pair="pair" in args))
    elif cmd == "probe" and len(args) > 1:
        asyncio.run(_probe(args[1], int(args[2]) if len(args) > 2 else 60))
    elif cmd == "startgame" and len(args) > 1:
        asyncio.run(_startgame(args[1],
                               int(args[2]) if len(args) > 2 else 90,
                               int(args[3]) if len(args) > 3 else 10,
                               int(args[4]) if len(args) > 4 else DEFAULT_VOLUME,
                               venue=venue, friendly_fire=friendly_fire))
    elif cmd == "deathmatch" and len(args) > 1:
        asyncio.run(_deathmatch(args[1],
                                int(args[2]) if len(args) > 2 else 5,
                                int(args[3]) if len(args) > 3 else 15,
                                int(args[4]) if len(args) > 4 else 69,
                                args[5] if len(args) > 5 else "primary",
                                venue=venue, friendly_fire=friendly_fire))
    elif cmd == "arena" and len(args) > 2:
        addrs, rest = _split_addrs(args[1:])
        asyncio.run(_arena(addrs,
                           int(rest[0]) if len(rest) > 0 else 3,
                           int(rest[1]) if len(rest) > 1 else 15,
                           int(rest[2]) if len(rest) > 2 else 69,
                           rest[3] if len(rest) > 3 else "primary",
                           venue=venue, friendly_fire=friendly_fire))
    elif cmd in ("fieldstart", "fieldresults") and len(args) > 1:
        addrs, rest = _split_addrs(args[1:])
        if cmd == "fieldstart":
            asyncio.run(_fieldstart(addrs,
                                    int(rest[0]) if rest else 69,
                                    rest[1] if len(rest) > 1 else "primary",
                                    venue=venue, friendly_fire=friendly_fire))
        else:
            asyncio.run(_fieldresults(addrs,
                                      int(rest[0]) if rest else 12))
    elif cmd == "diag" and len(args) > 1:
        asyncio.run(_diag(args[1]))
    elif cmd == "diagnose" and len(args) > 1:
        wait = int(args[2]) if len(args) > 2 and args[2].isdigit() else 10
        asyncio.run(_diagnose(args[1], wait))
    elif cmd == "fleet":
        asyncio.run(_fleet(_split_addrs(args[1:])[0]))
    elif cmd == "extraction-sim":
        _extraction_sim()
    elif cmd == "game-sim":
        _game_sim(args[1] if len(args) > 1 else "tdm")
    elif cmd == "play" and len(args) > 2:
        mode = args[1]
        addrs = [a for a in args[2:] if "=" not in a]   # guns (optionally ADDR@Gamertag)
        kvs = [a for a in args[2:] if "=" in a]
        asyncio.run(_play(mode, addrs, kvs))
    elif cmd == "diag-game" and len(args) > 1:
        asyncio.run(_diag_game(args[1], args[2:]))
    elif cmd == "ir-capture":
        port = args[1] if len(args) > 1 and not args[1].isdigit() else None
        secs = next((float(a) for a in args[1:] if a.replace(".", "").isdigit()), 15.0)
        _ir_capture(port, secs)
    elif cmd == "ir-emit" and len(args) > 1:
        bits, port, repeat, wait, gap_ms = _parse_ir_emit(args[1:])
        _ir_emit(bits, port, repeat, wait=wait, gap_ms=gap_ms)
    elif cmd == "reset" and len(args) > 1:
        asyncio.run(_reset(args[1]))
    elif cmd == "rename" and len(args) > 2:
        if not asyncio.run(_rename(args[1], " ".join(args[2:]))):   # keep multi-word names
            raise SystemExit(1)
    elif cmd == "enroll":
        asyncio.run(_enroll(" ".join(args[1:]) if len(args) > 1 else None))
    elif cmd == "usb-query":
        _usb_query(args[1] if len(args) > 1 else None)
    elif cmd == "armory":
        _armory()
    elif cmd == "stage":
        from .stage.server import main as _stage_main
        _stage_main(args[1:])
    elif cmd == "soak":
        _dispatch_soak(args[1:])
    elif cmd == "raw-bytes":
        _dispatch_raw_bytes(args[1:])
    elif cmd == "connect-metrics":
        _dispatch_connect_metrics(args[1:])
    elif cmd == "sounds" and len(args) > 1:
        addr = next((a for a in args[2:] if ":" in a and len(a) >= 17), None)
        _sounds(" ".join(a for a in args[1:] if a != addr and not a.startswith("--")), addr)
    elif cmd == "ir-range":
        port = args[1] if len(args) > 1 and not args[1].isdigit() else None
        nums = [float(a) for a in args[1:] if a.replace(".", "").isdigit()]
        secs = nums[0] if nums else 8.0
        expected = int(nums[1]) if len(nums) > 1 else None
        _ir_range(port, secs, expected)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
