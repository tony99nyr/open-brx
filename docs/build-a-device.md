# Connect your own device to Open BRX

You have a board (for example an ESP32) that already controls a BRX tagger over Bluetooth. This page tells you how
to make it a **player** in Mission Control (MC), in place of a phone, for one basic team deathmatch.

⚠️ **Nobody has tried this with a real third-party board yet.** The messages and the check below come from the real
MC server code and from our own stand-in client. Expect to find gaps. Please report them.

Credit: **LaserTagMods** (JEDGE/JBOX) discovered the BRX Bluetooth protocol that all of this stands on.

The full rules are in the specs. This page does not copy them:
[`spec/contracts.md`](spec/contracts.md) (the messages) · [`../protocol/brx-protocol.md`](../protocol/brx-protocol.md)
(the gun) · [`../app/src/engine.js`](../app/src/engine.js) (what the phone does, the reference behaviour) ·
[`../mcp/brx_mcp/mc/mock_node.py`](../mcp/brx_mcp/mc/mock_node.py) (the smallest working client).

## Your first hour

1. Raise the WebSocket buffer to 64 KB: build flag `-DWEBSOCKETS_MAX_DATA_SIZE=65536` (arduinoWebSockets). PSRAM helps.
2. Run `device_check --fast --trace --lan` (below) and point your board at the address it prints.
3. Connect and send `hello`. Get "connects and sends a valid hello" to PASS.
4. Add `time_req` and `status`. Get "syncs its clock" to PASS.
5. Add the frame guard, write the head and send `ack_config`.
6. Then do start, spawn, death, resend, respawn and end.

## What your board does

1. Join the same Wi-Fi network as the MC computer.
2. Open a WebSocket to `ws://<mc-ip>:8766/ws` and say `hello`.
3. Keep its clock in step with MC and send `status` every 2 seconds.
4. Write the frames MC sends to the gun, and tell MC what the gun answered.
5. Run the match by its own timers: countdown, spawn, death, respawn, end.
6. Send each hit, death and respawn as an event, and keep it until MC confirms it.

MC does not run the game for you. A player who walks out of Wi-Fi range must still play correctly.

## Test it with no tagger and no phone

From your clone (run `./start.sh --setup-only` or `start.cmd --setup-only` once):

```bash
cd mcp
../.venv/bin/python -m brx_mcp.mc.device_check --fast --trace --lan
```

That is for macOS and Linux. On Windows:

```bat
cd mcp
..\.venv\Scripts\python -m brx_mcp.mc.device_check --fast --trace --lan
```

Point your board at the address it prints. It runs the real MC server, adds a second, simulated player on the other
team, starts one short match and prints PASS or FAIL for each step, with what to do. It drops one event on purpose,
to prove that your board sends it again, unchanged.

Die early enough to see the respawn: the check prints how long you have. A later death gives `RETRY` and the result
`RUN AGAIN` (exit code 3), not a failure.

| Option | What it does |
|---|---|
| `--lan` | Listen on the network. Without it, only programs on the same computer can connect. |
| `--port 8766` | The port. |
| `--fast` | 5 s countdown, 30 s match, 3 s respawn. |
| `--trace` | Print every message in both directions. Keys, secrets, this computer's name, Wi-Fi names and IP addresses are removed. |
| `--no-death` | Skip the death, resend and respawn checks. |

With no gun, let your firmware fake the gun: answer the setup with the `gun_echo` line from the example below, and
use a test button that makes your code act as if the gun reported 0 health. MC cannot create a death for you.

To try your client code against a known good one, read `mock_node.py` and `mcp/tests/test_device_check.py`.

On WSL2 the LAN address is not reachable from other devices without extra Windows setup. Run the check with Windows
Python, or on a Mac or Linux computer. Allow the port in the computer's firewall.

## Finding MC

Type the address. MC prints it when it starts, on the `nodes:` line (the same address is inside the join QR code). No key, token or QR scan is
needed on the local network. MC also advertises `_openbrx._tcp` over mDNS, if you prefer to search.

## Every message has one shape

One WebSocket **text** message holds one JSON object:

| Field | Required | Meaning |
|---|---|---|
| `v` | yes | Always `1`. |
| `kind` | yes | The message type. |
| `id` | send it | Any unique text. |
| `t` | yes | Unix time in **milliseconds**. |
| `body` | yes | An object. |
| `seq` | on `event` only | Your event number: 1, 2, 3 and up. Never put it on `status`. |

Ignore a `kind` or a field that you do not know. MC adds new ones.

## The sequence

| Order | From your board | From MC |
|---|---|---|
| Connect | `hello` (within 5 s), then `bind` and 5 `time_req` | `welcome`, `time_res` |
| Lobby | `status` every 2 s | `assign` when the host adds you, maybe `tutorial` |
| Host pushes the game | write the head, then `ack_config` | `config` |
| Host presses start | `status` with `arm_state` `armed`, then `live` | `start` |
| Match | `event`: `hit_taken`, `death`, `respawn` | `ack`, `score`, maybe `feedback`, `alert` |
| End | end by your own timer, `status` `kitted` | `control` `end`, `result` |

The examples below come from one real run of the MC code with invented gun names. Lists marked "shortened" are longer
on the wire. Your ids, times and frames will differ: **always use what MC sends you, never copy these frames.**

## Messages your board sends

### `hello`

The first message on every socket.

```json
{
  "v": 1, "kind": "hello", "id": "20397019747d", "t": 1798839753529,
  "body": {
    "node_id": "esp32-a1b2c3", "node_type": "companion", "app_ver": "0.4.0+mybox",
    "gun": {"name": "Tactix-AB12", "tail": "AB12", "fw": "v4.32"}, "seq_next": 1
  }
}
```

| Field | Required | Notes |
|---|---|---|
| `node_id` | yes | Your own stable id. Keep it for the life of the board. |
| `node_type` | yes | `"companion"`. The value `"utility"` means a station, not a player. |
| `app_ver` | yes | Must read as `0.4.x` today, for example `"0.4.0+yourname"`. See below. |
| `seq_next` | yes | The number of your next event. |
| `gun` | in practice | `name` is the BLE advert name, `tail` its last part, `fw` the gun firmware. |
| `node_key` | on reconnect | The value from `welcome`. |

**The version rule is temporary.** MC refuses to start a match with a device whose `app_ver` is not `0.4.x`, because
that number currently means the phone app's version. A proper check for other devices is planned. Until then, your
version string goes after the `+`, and you must update the number when MC moves to a new one.

### `bind`

Send it after `welcome`, and again if the gun changes. Required: `node_id`, `gun_name`, `gun_tail`.

```json
{
  "v": 1, "kind": "bind", "id": "bd4a64ce697f", "t": 1798839753530,
  "body": {"node_id": "esp32-a1b2c3", "player_id": null, "gun_name": "Tactix-AB12", "gun_tail": "AB12"}
}
```

### `time_req`: keep your clock in step

Send 5 in a row after `welcome`, then one every 5 s. Required: `t_node`, your own clock in ms (any origin, but the
envelope `t` must be real Unix time).

```json
{"v": 1, "kind": "time_req", "id": "96724553095c", "t": 1798839753529, "body": {"t_node": 1798839753530}}
```

```json
{
  "v": 1, "kind": "time_res", "id": "ae3a71dde876", "t": 1798839753531,
  "body": {"t_node": 1798839753530, "server_t": 1798839753531}
}
```

**Units:** `t`, `server_t`, `go_live_t` and every field ending `_ms` are milliseconds. Fields ending `_s` are seconds.
Multiply by 1000 before you add one to a time.

When the answer arrives at your time `now`: `rtt = now - t_node`, `offset = server_t - (t_node + rtt / 2)`.
From the 5, keep the one with the smallest `rtt`. MC time is your time plus `offset`. The first time you finish this,
send `"synced": true` in `status`. MC does not push the game or start it before that. Use MC time for `go_live_t`,
the time limit and the `t` of every event.

### `status`

Every 2 s, and the first one straight away. No `seq`. MC marks a player stale after 8 s of silence.

```json
{
  "v": 1, "kind": "status", "id": "2778ea6fe8c9", "t": 1798839759532,
  "body": {
    "node_id": "esp32-a1b2c3", "player_id": "56f369c5", "match_id": "1a0ba1eac7", "hp": 45, "armor": 70, "ammo": 36,
    "alive": true, "shots": 0, "battery": 90, "fw": "v4.32", "arm_state": "live", "synced": true, "dropped": 0,
    "preflight": {"ssid_ok": true, "mc_reachable": true, "gun_linked": true, "headset_ok": true}, "pool_src": "gun",
    "config_id": "3f03ba05"
  }
}
```

Required: `node_id`, `arm_state`, `synced`. Send the rest too, because the host's screen uses them:

- `arm_state`: `idle`, `connected` (gun linked), `kitted` (has a player), `armed` (countdown), `live`.
- `hp`, `armor`, `ammo`, `alive`, `shots`, `player_id`, `match_id`.
- `preflight.gun_linked`: `false` shows GUN LINK LOST. `preflight.ssid_ok` or `mc_reachable` `false` shows WRONG WI-FI.
- `battery`: the gun's battery in percent. With none, MC shows a warning.
- `config_id`: the game your gun holds now. `pending`: events not yet confirmed.

The `preflight` fields about phones (`cellular_off`, `screen_on` and the like) come from our stand-in client. Leave
them out.

### `ack_config`

Send it after you wrote `config.frames.head` to the gun, every frame, in order.

```json
{
  "v": 1, "kind": "ack_config", "id": "1b033de77d0f", "t": 1798839755957,
  "body": {"config_id": "3f03ba05", "ok": true, "gun_echo": "$ALCD,32,100,0,192,0,*"}
}
```

| Field | Required | Notes |
|---|---|---|
| `config_id` | yes | From that `config` message. |
| `ok` | yes | `true` only if the slot-0 `$ALCD` came. |
| `gun_echo` | in practice | The gun's own slot-0 `$ALCD` line (third number `0`), received after you sent `$START`. Wait about 1.5 s after the last frame. Never invent it. |
| `err` | if `ok` is false | `"no_echo"` (the gun said nothing) or `"no_config"` (it answered, with no slot-0 `$ALCD`). |

A `$LCD` line alone is not proof: a gun with a broken weapon frame still answers with one. Send `ok: false` then.

### `event`: `hit_taken`, `death`, `respawn`

```json
{
  "v": 1, "kind": "event", "id": "dd019a0d22aa", "t": 1798839760200,
  "body": {
    "type": "hit_taken", "shooter_num": 2, "shooter_team": 1, "dmg": 30, "ir_proto": 0, "t": 1798839760200,
    "match_id": "1a0ba1eac7", "node_id": "esp32-a1b2c3", "player_id": "56f369c5"
  },
  "seq": 1
}
```

```json
{
  "v": 1, "kind": "event", "id": "a35361bd5844", "t": 1798839760700,
  "body": {
    "type": "death", "shooter_num": 2, "shooter_team": 1, "t": 1798839760700, "match_id": "1a0ba1eac7",
    "node_id": "esp32-a1b2c3", "player_id": "56f369c5"
  },
  "seq": 2
}
```

```json
{
  "v": 1, "kind": "event", "id": "ac192b28a702", "t": 1798839761700,
  "body": {
    "type": "respawn", "t": 1798839761700, "match_id": "1a0ba1eac7", "node_id": "esp32-a1b2c3",
    "player_id": "56f369c5"
  },
  "seq": 3
}
```

Every event body needs `type`, `t`, `match_id`, `node_id`, `player_id`. Then:

| `type` | Also required | Notes |
|---|---|---|
| `hit_taken` | `shooter_num`, `shooter_team`, `dmg` | One per hit that takes health, armour or shield. MC uses it for assists and accuracy. |
| `death` | `shooter_num`, `shooter_team` | Send once per life. This is how the other team scores. |
| `respawn` | none | When you revived the gun. |

Rules for events:

1. `seq` rises by 1 for every event. Store it so a reboot does not start again at 1. MC ignores a `seq` it has seen.
   If you lost your store, continue from `welcome.seq_hi + 1`.
2. Keep every event until an `ack` (or a `welcome`) shows `seq_hi` at or above its `seq`.
3. After a reconnect, send the ones still unconfirmed in one `event_batch`. Each carries its own `seq`.

```json
{
  "v": 1, "kind": "event_batch", "id": "285bbad779ed", "t": 1798839763038,
  "body": {
    "events": [
      {
        "type": "death", "shooter_num": 2, "shooter_team": 1, "t": 1798839762702, "match_id": "1a0ba1eac7",
        "node_id": "esp32-a1b2c3", "player_id": "56f369c5", "seq": 4
      }
    ]
  }
}
```

Required: `events`. MC answers with `ack`.

## Messages MC sends

### `welcome`

The answer to `hello`. Required: `session_id`, `server_t`, `seq_hi`. Keep `node_key` and send it in every later
`hello`, or MC refuses your reconnect (close code 4003) while it still thinks you are connected. `server_t` is only a
first guess at the time; it does not count as synced.

`node` holds your current state when MC knows you. The example is from a reconnect during a match, which is why it
holds the game, the frames and the start. If your board restarted mid-match, use them. If you are already playing that
match, do not write the head again.

```json
{
  "v": 1, "kind": "welcome", "id": "e9ba1857d480", "t": 1798839763036,
  "body": {
    "session_id": "187be88c", "server_t": 1798839763036, "seq_hi": 3, "started_at": 1798839753437,
    "server_name": "mc-laptop", "node_key": "EXAMPLE-KEY", "join": {"pub": null, "secret": "EXAMPLE"},
    "node": {
      "player": {
        "player_id": "56f369c5", "player_num": 1, "display": "RED ONE", "team_id": "red", "node_id": "esp32-a1b2c3",
        "gun_id": "Tactix-AB12", "loadout": {"weapons": [{"weapon_id": "assault_rifle"}]}, "voice": "male",
        "ready": false
      },
      "team": {"team_id": "red", "name": "RED TEAM", "color": "#ff5252", "tid": 0},
      "roster": [
        {"player_id": "56f369c5", "player_num": 1, "display": "RED ONE", "_shortened": "2 more keys"},
        {"player_id": "d4c10d25", "player_num": 2, "display": "BLUE ONE", "_shortened": "2 more keys"}
      ],
      "catalog": {"_shortened": "phone screen data"}, "policy": {"_shortened": "phone screen data"},
      "game": {"_shortened": "phone screen data"}, "standby": false,
      "config": {"_shortened": "the same object as config.config below"},
      "frames": {"_shortened": "the same object as config.frames below"},
      "start": {
        "match_id": "1a0ba1eac7", "go_live_t": 1798839759179, "config_id": "3f03ba05", "seq": 2, "countdown_s": 2
      },
      "match_id": "1a0ba1eac7", "score": {"_shortened": "the same fields as the score message"}
    }
  }
}
```

### `assign`

You are a player now: `player.player_id` and `player.player_num` (the number your gun's shots carry), `team`, and the
`roster`. `catalog` is the weapon list for the phone's pick screen; ignore it.

```json
{
  "v": 1, "kind": "assign", "id": "cf3c4e29b98f", "t": 1798839753576,
  "body": {
    "player": {
      "player_id": "56f369c5", "player_num": 1, "display": "RED ONE", "team_id": "red", "node_id": "esp32-a1b2c3",
      "gun_id": "Tactix-AB12", "loadout": {"weapons": [{"weapon_id": "assault_rifle"}]}, "voice": "male",
      "ready": false
    },
    "team": {"team_id": "red", "name": "RED TEAM", "color": "#ff5252", "tid": 0},
    "roster": [
      {
        "player_id": "56f369c5", "player_num": 1, "display": "RED ONE", "team_id": "red",
        "weapons": [{"weapon_id": "assault_rifle", "hir": [9], "cells": [{"proto": 0, "subtype": 0, "mag": 9}]}]
      }
    ],
    "catalog": {"_shortened": "phone screen data"}, "policy": {"_shortened": "phone screen data"},
    "game": {"_shortened": "phone screen data"}, "standby": false
  }
}
```

### `tutorial`

Write `frames` to the gun, in order, when you are not in a match. `end: true` closes a try-out. The host sends a
volume frame this way.

```json
{
  "v": 1, "kind": "tutorial", "id": "58f6b74da51d", "t": 1798839755531,
  "body": {"end": true, "frames": ["$VOL,90,0,*"]}
}
```

### `config`

The game. `config` holds the rules (`time_limit_s`, `respawn`, `health`, `teams`). `frames` holds everything you write
to the gun, ready made. Write `frames.head` now, then `ack_config`. Store the rest for later. A new `config` replaces
the old one.
Use `respawn_profile.spawn` and `.revive` to spawn; the `spawn` and `revive` lists outside it are for older apps.

```json
{
  "v": 1, "kind": "config", "id": "4678306d8762", "t": 1798839755952,
  "body": {
    "config": {
      "config_id": "3f03ba05", "mode": "tdm", "environment": "outdoor", "night": false, "time_limit_s": 600,
      "respawn": {"type": "auto", "delay_s": 10}, "scoring": {"frag_limit": null, "win_by": "kills"},
      "health": {"max_hp": 45, "max_armor": 70, "max_shield": 0, "preset": "standard"},
      "teams": [
        {"team_id": "red", "name": "RED TEAM", "color": "#ff5252", "tid": 0},
        {"team_id": "blue", "name": "BLUE TEAM", "color": "#3a86ff", "tid": 1}
      ],
      "loadout_policy": {"_shortened": "phone screen settings"},
      "presentation": {"_shortened": "phone screen settings"}, "game_byte": 1
    },
    "frames": {
      "config_id": "3f03ba05", "player_id": "56f369c5",
      "head": [
        "$VOL,90,0,*",
        "$CLEAR,*",
        "$START,*",
        "$GSET,0,0,1,0,1,0,0,1,*",
        "$PSET,1,0,45,70,0,50,,H44,JAD,VA5,,,,,,H06,,H02,H21,X49,U15,W71,,*",
        "$WEAP,0,,70,0,0,9,0,,,,,,,,100,850,32,384,1400,0,0,100,100,,0,,,R01,,,,D04,D03,D02,D18,,,,,32,192,75,*",
        "(shortened: 23 more)"
      ],
      "spawn": [
        "$PLAYX,0,*",
        "$SPAWN,,*",
        "$TMP,,,,,,,,-100,,,,*",
        "$TID,0,*",
        "$AMMO,0,32,384,1,*",
        "$BMAP,0,0,,,,,*"
      ],
      "revive": ["$SPAWN,,*", "$TMP,,,,,,,,-100,,,,*", "$TID,0,*", "$AMMO,0,32,384,1,*", "$BMAP,0,0,,,,,*"],
      "spawn_protect_off": "$TMP,,,,,,,,0,,,,*",
      "end": ["$SPAWN,,*", "$PLAYX,0,*", "$STOP,*", "$CLEAR,*", "$HLOOP,0,0,*", "$HLED,0,0,0,0,0,0,*"],
      "panic": ["$CLEAR,*", "$SP,99,*"],
      "cues": {
        "countdown": "$PLAY,VA81,4,6,,,,,*", "tick": "$PLAY,U16,4,6,,,,,*", "klaxon": "$PLAY,U16,4,6,,,,,*",
        "runway_30": "", "runway_20": "", "runway_10": "$PLAY,,4,6,VA85,,,,*", "game_over": "$PLAY,,4,6,VA33,,,,*",
        "_shortened": "more cues"
      },
      "swap_ms": 850, "callout_team": 2, "voice": {"_shortened": "9 keys"}, "cue_pools": {"_shortened": "6 keys"},
      "pset_pool": ["$PSET,1,0,45,70,0,50,,H44,JAD,VA3,,,,,,H06,,H37,H21,X49,U15,W71,,*", "(shortened: 2 more)"],
      "sir_pool": [
        ["$SIR,0,0,,1,0,0,1,,*", "$SIR,0,1,,36,0,0,1,,*", "$SIR,0,3,,37,0,0,1,,*", "(shortened: 9 more)"]
      ],
      "hit_audio": {"_shortened": "5 keys"}, "leds": {"_shortened": "25 keys"}, "headset": {"_shortened": "11 keys"},
      "gun": {"_shortened": "6 keys"}, "presentation": {"_shortened": "14 keys"},
      "respawn_profile": {
        "protect_ms": 0, "trigger_ms": 1500, "station_protect_ms": 2000,
        "spawn": ["$PLAYX,0,*", "$SPAWN,,*", "$TID,0,*", "$AMMO,0,32,384,1,*", "$BMAP,0,0,,,,,*"],
        "revive": ["$BMAP,0,98,,,,,*", "$SPAWN,,*", "$TID,0,*", "$AMMO,0,32,384,1,*"],
        "revive_station": [
          "$SPAWN,,*",
          "$TMP,,,,,,,,-100,,,,*",
          "$TID,0,*",
          "$AMMO,0,32,384,1,*",
          "$BMAP,0,0,,,,,*",
          "$HLED,6,2,150,150,10,7,*"
        ],
        "trigger_live": "$BMAP,0,0,,,,,*", "shield_on": "$HLED,6,2,150,150,10,7,*",
        "shield_off": "$HLED,9,0,,,10,,*"
      }
    },
    "roster": [
      {
        "player_id": "56f369c5", "player_num": 1, "display": "RED ONE", "team_id": "red",
        "weapons": [{"weapon_id": "assault_rifle", "hir": [9], "cells": [{"proto": 0, "subtype": 0, "mag": 9}]}]
      },
      {
        "player_id": "d4c10d25", "player_num": 2, "display": "BLUE ONE", "team_id": "blue",
        "weapons": [{"weapon_id": "assault_rifle", "hir": [9], "cells": [{"proto": 0, "subtype": 0, "mag": 9}]}]
      }
    ]
  }
}
```

### `start`

Required: `match_id`, `go_live_t` (MC time), `config_id`, `seq`, `countdown_s`. A later `start` with a higher `seq`
replaces the one you hold.

Which `start` to act on (the phone's rule, `startAt` in `engine.js`):

- `seq` counts only within one MC session (`welcome.session_id`). A restarted MC can send a lower `seq`: take it.
- In the same session, ignore a lower `seq`. The same `seq` and `match_id` again changes nothing.
- Ignore a `start` for a match you already ended.
- After a `panic`, ignore that `match_id` unless `seq` is higher, in any session.

```json
{
  "v": 1, "kind": "start", "id": "d1902b2f85cc", "t": 1798839755977,
  "body": {
    "match_id": "410676de8e", "go_live_t": 1798839760977, "config_id": "3f03ba05", "seq": 1, "countdown_s": 5
  }
}
```

### `ack`

```json
{"v": 1, "kind": "ack", "id": "a4d88850dae1", "t": 1798839760200, "body": {"seq_hi": 1}}
```

### `control`

Required: `cmd`.

```json
{"v": 1, "kind": "control", "id": "4ff50b007f76", "t": 1798839756478, "body": {"cmd": "abort_start", "seq": 1}}
```

```json
{
  "v": 1, "kind": "control", "id": "bec773c700f4", "t": 1798839765539,
  "body": {"cmd": "end", "match_id": "1a0ba1eac7"}
}
```

| `cmd` | What you do |
|---|---|
| `end`, `recall` | Write `frames.end`, send `arm_state` `kitted`. Ignore it if it names another `match_id`. |
| `abort_start` | Act only on the start you hold (below). Countdown: cancel it, write `$PLAYX,0,*`. Live: end. |
| `panic` | First cancel everything pending (see below), then write `frames.panic`. |
| `clock_resync` | Send a new burst of 5 `time_req`. |
| `respawn`, `resync`, `relink` | Host repair buttons. Optional. Answer with an `event` of type `operator_result` (`cmd`, `ok`, `why`). |

**`panic` means stop now.** In this order:

1. Cancel every pending timer and write: the countdown, the spawn at `go_live_t`, a respawn, the `trigger_live`
   unlock, the protection end and any queued frames.
2. Write `frames.panic`.
3. Remember that start's `match_id` and `seq`. Ignore a `start` with the same `match_id` and a `seq` no higher, even
   from a `welcome` after a reconnect or from a new MC session.

**`abort_start` must match the start you hold.** Ignore it if it names another `match_id`. In the countdown, act if it
has no `seq` or your start's `seq`. When live, act if it has your start's `seq`, or no `seq` and your `match_id`.

Do step 1 for `end` and `abort_start` too. A respawn that fires after a stop leaves the gun half set up.

### `feedback`, `score`, `result`, `alert`

Display only. `feedback` with `kind` `kill` or `hit` is your chance to flash or play a sound (the phone writes
`$SFLASH,*`). `score` and `result` are the scoreboard. `alert` is a text to show. A board with no screen can ignore
all four.

```json
{
  "v": 1, "kind": "feedback", "id": "accd0f1527c7", "t": 1798839759198,
  "body": {
    "kind": "hit", "t": 1798839759229, "victim": "d4c10d25", "victim_num": 2, "victim_display": "BLUE ONE",
    "dmg": 200, "player_id": "56f369c5"
  }
}
```

```json
{
  "v": 1, "kind": "score", "id": "54cbf678730e", "t": 1798839757532,
  "body": {
    "player_id": "56f369c5", "display": "RED ONE", "team_id": "red", "kills": 0, "deaths": 0, "assists": 0,
    "shots": 0, "shots_total": 0, "hits": 0, "accuracy": null, "acc_provisional": true, "kd": 0.0, "streak": 0,
    "medals": [], "best_streak": 0, "multi_best": 0, "first_blood": false, "after_end_kills": 0,
    "after_end_deaths": 0,
    "board": {
      "teams": [{"team_id": "red", "name": "RED", "score": 0}, {"team_id": "blue", "name": "BLUE", "score": 0}],
      "cap": null
    },
    "rows": [
      {
        "player_id": "56f369c5", "display": "RED ONE", "team_id": "red", "kills": 0, "deaths": 0, "assists": 0,
        "shots": 0, "shots_total": 0, "hits": 0, "accuracy": null, "acc_provisional": true, "kd": 0.0, "streak": 0,
        "medals": [], "best_streak": 0, "multi_best": 0, "first_blood": false, "after_end_kills": 0,
        "after_end_deaths": 0
      },
      {
        "player_id": "d4c10d25", "display": "BLUE ONE", "team_id": "blue", "kills": 0, "deaths": 0, "assists": 0,
        "shots": 0, "shots_total": 0, "hits": 0, "accuracy": null, "acc_provisional": true, "kd": 0.0, "streak": 0,
        "medals": [], "best_streak": 0, "multi_best": 0, "first_blood": false, "after_end_kills": 0,
        "after_end_deaths": 0
      }
    ]
  }
}
```

```json
{
  "v": 1, "kind": "alert", "id": "218a18fb889b", "t": 1798839759198,
  "body": {"kind": "lead_taken", "text": "YOUR TEAM TAKES THE LEAD", "player_id": "56f369c5", "t": 1798839759198}
}
```

```json
{
  "v": 1, "kind": "result", "id": "227229c190e1", "t": 1798839767042,
  "body": {
    "match_id": "1a0ba1eac7", "outcome": "lose", "winner": {"team_id": "blue"}, "mode": "tdm", "win_by": "kills",
    "team_scores": [
      {"team_id": "red", "name": "RED TEAM", "score": 1},
      {"team_id": "blue", "name": "BLUE TEAM", "score": 2}
    ],
    "rows": [
      {
        "player_id": "d4c10d25", "display": "BLUE ONE", "team_id": "blue", "kills": 2, "deaths": 1, "assists": 0,
        "shots": 0, "shots_total": 0, "hits": 1, "accuracy": null, "acc_provisional": true, "kd": 2.0, "streak": 2,
        "medals": ["DOUBLE KILL"], "best_streak": 2, "multi_best": 2, "first_blood": false, "after_end_kills": 0,
        "after_end_deaths": 0
      },
      {
        "player_id": "56f369c5", "display": "RED ONE", "team_id": "red", "kills": 1, "deaths": 2, "assists": 0,
        "shots": 0, "shots_total": 0, "hits": 1, "accuracy": null, "acc_provisional": true, "kd": 0.5, "streak": 0,
        "medals": ["FIRST BLOOD"], "best_streak": 1, "multi_best": 1, "first_blood": true, "after_end_kills": 0,
        "after_end_deaths": 0
      }
    ],
    "my": {
      "player_id": "56f369c5", "display": "RED ONE", "team_id": "red", "kills": 1, "deaths": 2, "assists": 0,
      "shots": 0, "shots_total": 0, "hits": 1, "accuracy": null, "acc_provisional": true, "kd": 0.5, "streak": 0,
      "medals": ["FIRST BLOOD"], "best_streak": 1, "multi_best": 1, "first_blood": true, "after_end_kills": 0,
      "after_end_deaths": 0
    },
    "honors": [], "provisional": false, "t": 1798839767042
  }
}
```

You can also ignore `pull_log`, `join`, `loadout_ack`, `station_config`, `station_update` and `action_ack`.
`apply` asks you to write `frames` now: do it only while you are live.

## Gun timing: what your board owns

- [ ] After `config`: write `frames.head`, collect the gun's echo, send `ack_config`. The gun is not spawned yet, and
      the head's `$SIR` rows are silent: nothing can hit it.
- [ ] If you wrote `frames.end` or `frames.panic` since the head, write the head again before a new match.
- [ ] Countdown: play `cues.runway_30`, `runway_20`, `runway_10` at those seconds left (skip empty ones), `cues.tick`
      each second from 9 to 4, and `cues.countdown` at 3.
- [ ] 3 s before go-live: send the head's `$GSET` frame again, then **one** list from `sir_pool`, every frame of it.
      Without this the gun cannot be hit.
- [ ] At `go_live_t`: write **one** frame from `pset_pool`, then all of `respawn_profile.spawn`, then `$SFLASH,*` and
      `cues.klaxon`. If `health.max_shield` is above 0, then write `$LIFE,0,0,<max_shield>,*`.
- [ ] Read the gun all the time. `$HIR` is a hit (keep the last one: shooter and team). `$HP` gives health, armour and
      shield. A fall in the `$ALCD` magazine count is a shot. One notification can hold two messages, so split at
      every `$`, not only at `*`.
- [ ] `$HIR` with protocol `15` is a beacon, not a hit.
- [ ] Death: `$HP` health 0. Send `death` once, with the shooter from the last damaging `$HIR` of the last 2 s.
- [ ] Respawn after `config.respawn.delay_s` when `respawn.type` is `auto`: write one `pset_pool` frame, all of
      `respawn_profile.revive`, then `respawn_profile.trigger_live` after `trigger_ms`. If `protect_ms` is above 0,
      write `spawn_protect_off` after it. Send `respawn`.
- [ ] At `go_live_t + time_limit_s * 1000`: write `frames.end` and `cues.game_over`, even with no Wi-Fi.
- [ ] Your own shot must never damage you. If a `$HIR` names your own `player_num`, do not report it.

`player_num` is `shooter_num` in other players' events. `teams[].tid` is `shooter_team`.

The frame layouts (`$HIR`, `$HP`, `$ALCD`) are in [`../protocol/brx-protocol.md`](../protocol/brx-protocol.md).

### One worked example

The host starts with a 15 s countdown. `respawn.delay_s` is 10, `trigger_ms` is 1500, `time_limit_s` is 600, and the
frames are the ones in the `config` example. `T` is `go_live_t`.

| Time | The gun says | Your board writes | Your board sends |
|---|---|---|---|
| T-10 s | | `cues.runway_10` | `status` `armed` |
| T-9 to T-4 | | `cues.tick` each second | |
| T-3 s | | `cues.countdown`, `$GSET,...` from the head, one `sir_pool` list | |
| T | | `$PSET...` (one of `pset_pool`), `$PLAYX,0,*`, `$SPAWN,,*`, `$TID,0,*`, `$AMMO,0,32,384,1,*`, `$BMAP,0,0,,,,,*`, `$SFLASH,*`, `cues.klaxon` | `status` `live`, `alive` true |
| T+40 s | `$HIR,...`, then `$HP` with less health | | `hit_taken` |
| T+41 s | `$HIR,...`, then `$HP,0,0,0,*` | | `death`; `status` `alive` false |
| T+51 s | | one `$PSET`, `$BMAP,0,98,,,,,*`, `$SPAWN,,*`, `$TID,0,*`, `$AMMO,0,32,384,1,*` | `respawn`; `status` `alive` true |
| T+52.5 s | | `$BMAP,0,0,,,,,*` (the trigger works again) | |
| T+600 s | | all of `frames.end`, `cues.game_over` | `status` `kitted` |

## Reconnect

Wi-Fi drops are normal. Keep playing. Retry with a growing pause (1 s, 2 s, 4 s, up to about 10 s), send `hello` with
the same `node_id` and your `node_key`, then `bind`, 5 `time_req`, the unconfirmed events, and `status` again. Your
match timers keep running while you are away.

## Message sizes: raise your library's limit

Measured on one team deathmatch with the MC code at the date of this page (bytes of the JSON text):

| Message | 2 players | 8 players | 32 players |
|---|---|---|---|
| `welcome`, first connect, already on the roster | 15.0 KB | 16.0 KB | 20.2 KB |
| `welcome`, reconnect with a game loaded | 28.4 KB | 31.2 KB | 42.4 KB |
| `config` | 12.7 KB | 13.7 KB | 17.9 KB |
| `assign` | 14.6 KB | not measured | not measured |

1 KB here is 1000 bytes. MC never sends a message above 64 KiB (65,536 bytes). Sizes grow as weapons and players are
added, so **accept 64 KiB**.

⚠️ The common Arduino library `arduinoWebSockets` (Links2004) sets `WEBSOCKETS_MAX_DATA_SIZE` to 15 KB (15,360 bytes)
on ESP32 and closes the socket with code 1009 for a larger message (checked in its source, `src/WebSockets.h` and
`src/WebSockets.cpp`). Your first connection can work and your reconnect in the middle of a match then fails. Set the
limit with a build flag such as `-DWEBSOCKETS_MAX_DATA_SIZE=65536`, and check that you have the free memory for the
message and for the parsed JSON. We have not checked other libraries.

## Safety rules

### Check every frame before the Bluetooth write

Put one guard in the last function that writes to the gun, so that nothing goes round it: `head`, spawn, respawn,
`end`, `panic`, `tutorial`, `apply` and your own test code. It is the phone's rule
([`../app/src/engine.js`](../app/src/engine.js), `deniedCommand`): refuse a frame whose command word is on the deny
list, or starts with `!`, `^` or `&` (the gun's internal radio-module messages, which no list names). The word is the
text between `$` and the first comma, without spaces or a final `*`, in any letter case. This version also refuses a
frame that does not start with one `$`, holds a second one or holds any non-ASCII byte, which is stricter than the
phone.

```cpp
#include <ctype.h>
#include <string.h>

// true = never write this frame to the gun
bool denied_frame(const char *f) {
  static const char *const DENIED[] = {
  "ASKSN", "BOOM", "BURN", "CDFU", "CLEARDEVICE", "DDFU", "DEV", "DPLAY", "DTYPE", "DUTY",
  "FACTORY", "FTST", "GPAIR", "GPAIRX", "HEADDFU", "INQ", "IRT", "MUZ", "PAIR", "PIN", "RESET",
  "SETUP", "SITE", "SOL", "TSTRNAME", "VIBTOGGLE", "ZOFF", "ZOM", "ZOMBIEKEYACTIVE", "ZON", "ZTOG",
  };
  if (f[0] != '$' || strchr(f + 1, '$')) return true;
  for (const char *q = f; *q; q++)
    if ((unsigned char)*q > 127) return true;   // e.g. a no-break space, which hides a word from the list
  const char *p = f + 1, *end = strchr(p, ',');
  if (!end) end = p + strlen(p);
  while (p < end && isspace((unsigned char)*p)) p++;
  while (end > p && isspace((unsigned char)end[-1])) end--;
  while (end > p && end[-1] == '*') end--;
  while (end > p && isspace((unsigned char)end[-1])) end--;
  if (p == end) return false;
  if (strchr("!^&", *p)) return true;
  char word[24];
  size_t n = (size_t)(end - p);
  if (n >= sizeof word) return false;   // longer than any denied word
  for (size_t i = 0; i < n; i++) word[i] = (char)toupper((unsigned char)p[i]);
  word[n] = 0;
  for (size_t i = 0; i < sizeof DENIED / sizeof *DENIED; i++)
    if (strcmp(word, DENIED[i]) == 0) return true;
  return false;
}
```

### The other rules

- **Never modify the stock tagger firmware.** All control is the Bluetooth serial protocol. A power cycle restores a gun.
- Write only the frames MC sends and the documented commands. The known commands are in
  [`../mcp/brx_mcp/protocol.py`](../mcp/brx_mcp/protocol.py) (`KNOWN_COMMANDS`).
- **Never send a denied command** (`DENIED_COMMANDS` and `HANG_PRONE_COMMANDS` in that file; the node deny list in
  [`../mcp/brx_mcp/mc/envelope.py`](../mcp/brx_mcp/mc/envelope.py) is the same set). They can wipe, reflash or lock up a gun.
- **Never leave a gun on a bare `$CLEAR`.** It then ignores every hit while it looks alive. Send the head and the
  `$SIR` rows again, or power cycle the gun.
- `frames.panic` (`$CLEAR,*`, `$SP,99,*`) stops a gun. It is also unhittable until you set it up again.

## What we keep stable, and what is yours

We keep: the envelope, the `hello` to `welcome` handshake, and the messages and required fields on this page. A test
checks that every example here still passes the MC validator. The wire is not frozen: new optional fields and kinds
appear, and the version rule above will change. Run `device_check` again after you update your clone.

Yours: your firmware, your Bluetooth link to the gun, your timing, your hardware, and your players' support. We have
not checked any board of yours and cannot test it for you.

## Not covered here

Weapon swap, reload, shields that recharge, perks, stun and poison effects, powerups, hills and other modes. The phone
does all of these; `engine.js` is the reference. For a first game, choose plain team deathmatch and tell your player
that those features can misbehave on the board.

A bug in MC: run `./start.sh --report` and attach the zip to a GitHub issue (see `CONTRIBUTING.md`).
