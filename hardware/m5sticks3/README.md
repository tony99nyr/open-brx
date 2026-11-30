# M5StickS3 station node

The first hardware Station (the ESP32 objective box of `../brx-station-spec.md`) in a case you can
buy: an M5StickS3 ($21.50, ESP32-S3, IR both ways, 1.14" screen, speaker, 250 mAh) running one
sketch. This is the ONE place to work with it: build, flash, bench, and how the firmware works.

IR protocol credit: **LaserTagMods** (JEDGE/JBOX) decoded the BRX tag; `protocol/brx-ir-protocol.md`
is our bench-verified copy.

## What it is

A kind-5 control-point station (`docs/spec/utility.md` §5d). It runs one of two modes:

- **BRIDGE** (default): the Stick sits beside a stock grenade and repeats what the grenade's own
  beacon says. It decides nothing; the grenade is the authority.
- **HILL**: the Stick is the hill. It takes shots on its own receiver and decides ownership itself.

Either way it advertises the owner over BLE, in the same kind-5 packet every HUD phone already
decodes, and emits BRX IR words on its own LED or a Grove emitter.

How it fits the game:

- Phones accept the Stick's IR words only when the game's `station_source` is `grenade`. The Stick
  behaves like a grenade on the wire in both modes. Whether a Stick should get its own
  `station_source` value, instead of borrowing `grenade`'s, is the open **H8** decision
  (`docs/spec/utility.md` §5g.7).
- For 1.0.0 the Stick is an MC-armed **Bluetooth station** in HELD mode (`docs/release-1.0.md`, "Utility
  stations"): Mission Control arms it over Wi-Fi with a `hello`/`welcome`/`station_config` like any utility phone,
  and it runs a respawn station, a pickup or a hill. The respawn station is proven (bench 2026-09-24) and so is the
  pickup, with or without Mission Control in reach (sitting B, 2026-09-25). The BRIDGE and HILL IR modes above are
  the original prototype; the Stick does not receive IR in 1.0.0.

## Bluetooth stations (MVP)

Tony's decision (2026-09-24): an MC-armed Stick station is **Bluetooth-only** for the MVP. It reads
the players' own adverts (role 2: id = player number, team, state bit 0 = alive) with one passive BLE
scan, 1 s windows every 1.2 s, beside its own advert. The rules are ports of the phone station's code
(`presence.h`, host-tested in `test/test_presence.cpp` and cross-checked against the JS):

- **Hill** (`control`): presence capture, `app/src/control.js`. A player counts when in the circle and alive, on
  team 0, 1 or 3 (team 2 is refused, F82). A player is present after the smoothed RSSI (EMA alpha 0.35) stays at or
  above the threshold for 0.8 s. A present player leaves only after its exit level (the median of the last 2 s of
  adverts) stays `EXIT_BAND_DB` (3 dB) below it for 4 s (`contract::PRESENCE_EXIT_GRACE_MS`, generated into `contract.gen.h`), or after 4 s with no advert. A credible sighting (the median of the adverts heard
  in the last 2 s, `PRESENCE_SIGHT_WINDOW_MS`, at or above the threshold) also puts a player in the circle for 4 s
  (`contract::PRESENCE_SIGHT_MS`), before the dwell (F440). Rate = net x 100 /
  10 s per second, where net is the leading team minus the largest single other team, capped at 3. C.7: a player
  under the band for 1 s or more (`contract::PRESENCE_FADE_AFTER_MS`) is fading. It still contests, but the leading
  team's capture count leaves it out, so it builds nothing.
  An enemy-held point drains to neutral before it builds. Ticked every 250 ms; the advert republishes
  a state change at once and progress at most once a second. A capture also sends the S57 IR capture
  word once, and the hill beacon still goes out every 5 s.
- **Respawn**: advertises state 1 ("ready"; phones ignore a respawn advert with state 0), and does
  nothing else for the MVP. Revive feedback is post-MVP (Tony, 2026-09-24): behind one switch,
  `REVIVE_FEEDBACK_ENABLED` in `presence.h` (off; build with `-DBRX_REVIVE_FEEDBACK=1` to turn it on),
  a respawn Stick scans for players, counts revives (a present player's alive bit going 0 to 1),
  shows the count and a green REDEPLOY flash, takes the `REDEPLOY` serial command, and reports
  `revives` in the status. Off, it runs no scan at all, which also ends the scan-vs-advert flicker
  seen at the bench. The host tests build both ways.
- **Pickup**: unchanged.

Hill and respawn presence use MC's threshold, or the Stick's own default when MC sends none (see THRESHOLD
below); the pickup claim has no RSSI floor at all (see CLAIM below). A hill's owner is saved in NVS on each change of hands (never on a
progress tick), tagged with the game and station id, so a Stick restarted from its restored config
comes back held by that owner with the possession tally saved at that change (F332). The save is
tagged with the MC session too, so a new session, a new game, another id, `release_utility` or the
operator's point RESET clears it. The hill and available pickup scans run at 50% duty (window 50 of interval 100);
bench to confirm they still hear every phone. A
respawn Stick runs no player scan at all while revive feedback is off (the default, `presence.h`).
mDNS discovery is asynchronous, so the hill never waits on it.

**Arm hill Sticks with `station_source` `phone`, or leave it absent.** A phone follows a control
advert only then (`engine.js _hillSourceAllowed`); under `grenade` it follows the IR beacon instead.
**IR receive is post-MVP (F314):** it drives only the bench HILL/BRIDGE below.

## The static hill: it follows the live game (F658)

A Stick hill set up once plays every following game with no walk-out, no Wi-Fi and no re-arm. Player phones on an app with F658
set the `live` bit (advert byte 10, 128) from go-live to the whistle. Once the hill hears any live-bit player it
follows the newest live game (`presence.h` `HillFollower`, the same rules as `control.js`): it counts only live-bit
players of that game, advertises that game's byte, and ignores MC's go-live and deadline (no WAITING). It freezes at MATCH OVER when the
followed game ends here: a whistle or end info heard from a phone of it, or MC's END for that game's byte. It
keeps one tally per game byte, four at most; a byte unheard for 10 minutes starts fresh. Presence is keyed by game
and player number while a hill is assigned. The ring is saved in NVS as `hill_ring` (`encode_hill_ring`) when follow
mode starts, on a game switch, on a change of owner and at most every 30 s while the tally grows, and restored at boot
after the saved config. After a power-on (`esp_reset_reason()` is `ESP_RST_POWERON`) every restored game starts fresh, since
the Stick cannot know how long it was off; a brownout, watchdog or panic reset keeps the ring. Another live game takes
the hill only with more live players on the point than the current one. While following, the older `hill_v1` save is not written. The status `control` block adds
`follows: true` and `games`. Every control status also carries `own_ms`, the owned clock for Domination (per tid, while
that team owns the point, contested or empty), and each ring entry saves it beside the hold tally. The `hill_v1` save
carries it too (record `v2|...`); a `v1|` record from older firmware restores with `own_ms` 0. Serial prints `HILL FOLLOWS game=<n> from=<m>` on a switch. The point RESET clears the
ring. A hill that never hears the bit runs the A68 rules below. A86: a player counts only when its advert scope
names this hill (the control kind bit in byte 8 and the bit `id % 16` of the map in bytes 6 and 15), so a phone with
no scope (0.4.33 and older) counts nowhere and an unassigned hill stays inert. Spec: `docs/spec/utility.md` §5d.8.

## The static powerup: it follows the live game too (F658)

A Stick powerup follows the players' live game the way the hill does (`station_link.h` `PowerupFollower`, the same rules
as `powerup.js`). It counts only a player whose scope names it (the powerup kind bit and its own id bit) with the live
bit, at any signal strength. A new live game starts the item's clock at its first sighting: the first spawn `first_at_s`
later, then every `spawn_every_s`. Another live game takes the station only with more such players heard than the
current one, and a byte unheard for 10 minutes starts again. While following, only live players of the followed game
can claim, the advert carries the followed byte, MC's `station_update` for another game is ignored, and MC's END does
not freeze the item. The first follow into MC's own game keeps a schedule that MC's START anchored. A powerup now scans
and ticks presence all the time, taken or not, so a new game reaches it while its item is taken. The follower and the
item are saved in NVS as `pu_follow` (`encode_powerup_follow`) when follow mode starts, on a switch, a spawn or a claim,
and restored at boot; after a power-on the game is marked stale, so its next sighting starts the clock again. The
status adds `powerup: {follows, game, games}`. Serial prints `POWERUP FOLLOWS game=<n> from=<m>` on a switch. Spec:
`docs/spec/utility.md` §5d.9 and `docs/spec/powerups.md`.

## Timed HELD hills (A68)

MC sends `duration_ms` for a timed game from LOAD onward. A HELD hill that leaves Wi-Fi before START anchors go-live on the first alive player advert with its game byte, at any RSSI, from a player it has already heard down in this game (`anchor_hill_on_advert`). Lobby phones advertise down, so arm the Stick at MC with the phones in the lobby. A phone still alive from the last match cannot anchor. Until the anchor the hill shows WAITING and counts nothing; the 60 s offline go-live is only for a config without a duration. The hill then counts to its local deadline and freezes its owner and hold tally at MATCH OVER. START timing overrides the fallback if the Stick hears it. A new game byte clears the anchor. The time left is saved in NVS (`hclk_*`, `SavedHillClock`) at the anchor, at most every 30 s, and as 0 at the whistle, so an offline restart resumes the whistle late by at most 30 s plus the time off. Untimed matches and operator or objective ends cannot reach an offline Stick. HELD is the MVP field mode and the boot default when no mode is saved; a saved `LINK MUSTER` still wins. A same-game config without START (MC in LOBBY, or an abort) stops an anchored or resumed hill and erases the saved clock.

**Flash writes per match** (a 7200 s timed hill, the worst case): the hill clock 241 (the anchor, one per 30 s, 0 at the whistle); the A58 lock snapshot about 121 (LOAD, START, one per minute, the clear at END); the station config about 3 (LOAD, START, END); the typed MC URL 0 (only on `MC <url>`); the last good MC 0 (only when a welcome comes from a new LAN address); range edits 0 (refused while the lock is on). The hill tally (F557) about 240 more (at most one per 30 s while it grows), plus one per owner change and one at the whistle. The total is about 600. Each clock save puts four keys, of which only `hclk_rem` changes; a tally save rewrites `hill_v1` and the hold keys, and NVS skips the keys whose value is unchanged.

**Flash write failures (O12) and the version (O13).** Every NVS write is checked. A failed write prints `ERR NVS <key> write failed (<n> of <m> bytes)` and raises `nvs_fail` on the status; MC shows a STICK CANNOT SAVE TO FLASH line (replace the Stick: an upload leaves the NVS partition as it was). The hill owner is saved as `hill_v1` AND the five older `hill_*` keys (dual-write, so a downgrade still reads it). Boot reads `hill_v1` first, and falls back to the legacy keys when it is missing or fails its range checks. A refused `MC <url>` prints `ERR MC url refused: <why> (saved url unchanged)`. The Stick reports `app_ver` as `<sketch version>+<short git sha>`: `stick.py compile` and `flash` pass `-DBRX_FW_SHA=<sha>` (with `_dirty` for an unclean sketch folder), and a build without it reports `+unknown`. MC flags a Stick below `STATION_MIN_FW` (`mcp/brx_mcp/mc/types.py`) with STICK FIRMWARE TOO OLD: REFLASH IT. Bump `stationAppVer` in `mc_link_glue.h` and that floor together.

## Hardware and pins

| pin | role | note |
|---|---|---|
| G42 | IR receiver | RMT only. M5's own IR example uses this pin (docs.m5stack.com/en/arduino/m5sticks3/ir_nec) and warns the speaker amplifier must be off or reception fails. The sketch never brings the speaker up |
| G46 | onboard IR LED | default transmit pin |
| G9 / G10 | Grove port (SDA / SCL) | the SK6812 LED strip's data pin when a strip is plugged in (`STRIPPIN 9\|10`, persisted; the bench found data on G9, 2026-11-14); see "LED strip" below. Otherwise the yellow-wire question: M5's own StickS3 pinout page (docs.m5stack.com/en/core/StickS3) says the yellow wire is SDA = G9. An earlier firmware comment guessed the opposite (SCL = G10 on the yellow wire, from M5Unified's port mapping, not the pinout page). The firmware accepts either as a Grove emitter pin (`TXPIN 9` or `TXPIN 10`), so this is safe to leave open until the bench settles which one lights the emitter |
| G11 / G12 | buttons A / B | bench mode (no Wi-Fi set): hold A 1 s resets the point to neutral, hold B 2 s toggles BRIDGE / HILL, an A click shows DIAGNOSTICS. Only a hold changes state, so a knock cannot flip a point. With Wi-Fi set, see "Buttons and power" |
| small side button | power, and download mode | this is the Stick's power button. Held while plugging in USB, it puts the board into download mode (needed once, on the first flash over factory firmware only) |
| HAT header | EXT_5V, GND, G1-G8, G10, G43, G44 | where a ring or an external emitter goes when the Grove port is busy |

The speaker amplifier must stay off: the sketch calls `M5.Speaker.end()` and sets `internal_spk =
false`, matching M5's own warning above. Nothing needs wiring for the first bench gates; only the
Grove pin question needs hardware in hand.

## Power

The IR receiver and the onboard IR LED both run off the M5PM1 EXT_5V rail, which M5Unified leaves
off by default (docs.m5stack.com/en/arduino/m5sticks3/m5pm1: disabling EXT_5V "turns off power to
the Grove interface, Hat EXT_5V interface, and IR TX/RX"). The firmware turns it on with
`M5.Power.setExtOutput(true, m5::ext_none)` in `setup()`. Without that call the receiver hears
nothing at all: the first bring-up saw only short random pulses until this call was added.

## LED strip

The station light is an M5Stack SK6812 strip (A093-B, 1 m, 60 LEDs) on the Grove port. `led_strip.h` holds the
patterns, the power cap and the wire bytes (host-tested in `test/test_strip.cpp`); `m5sticks3.ino` sends them with
the ESP32 core's RMT at 10 MHz, so no library is added.

Power is the hard limit. The Grove 5 V (EXT_5V) gives about 0.38 A, and 60 LEDs at full white take about 3.6 A.
The firmware estimates every frame (about 20 mA per channel at 255, plus about 1 mA idle per LED) and scales it
down to 300 mA before it is sent. So the full strip in one colour is dim, and one lit LED stays at full brightness.

Bench 2026-11-14 (brx1 with Tony): the data pin is G9, GRB is the right byte order, and `STRIP white` at the cap ran
20 s and more with no reboot. No meter measured the current, so the 300 mA is still an estimate.

The strip has its own team palette (`STRIP_TEAM_RGB` in `led_strip.h`): saturated red, blue, yellow and purple. The
screen's colours read wrong on an SK6812 (the rose red reads pink), so do not copy them across.

By default the strip shows the station's role (`strip_roles.h`, from the same `StickState` the screen uses, so a
bench HILL shows it too):

| role | strip |
|---|---|
| hill, neutral or waiting to open | dim white |
| hill, being captured (or drained) | fills from LED 0 in that team's colour, at the capture progress; the rest dim white |
| hill, owned and scoring (`hill-owned`) | owner colour: four slow 2 s pulses (8 s), then a 1.2 s cascade (a bright band runs from LED 0 to the far end), repeating (Tony 2026-11-15). Only while a living owner player is counted on the point and no other team is (F554: only then does the owner score) |
| hill, owned and not scoring (`hill-owned-idle`) | the owner's colour, steady at 8 % (`STRIP_OWNED_IDLE_PCT`), no pulse: nobody of the owner is on the point. Tony 2026-11-15, option 1. On a long strip at the Grove cap, each channel the colour uses stays at 1 or more, so the four teams stay apart at 144 LEDs (F675) |
| hill, contested | the two largest teams' colours in turn, 400 ms each |
| hill, game over (`hill-ended`) | the owner's colour, dim (a third) and still. A hill that follows the live game (F658) ends when the game ends: a whistle or end info heard from a phone of it, or MC's END for that game's byte. A quiet spell is no end (in Domination the players may be at other hills), so a hill that hears neither stays owned until the next game takes it |
| respawn | steady team colour at half the budget; a full-budget flash on each respawn (only with the post-MVP revive feedback) |
| power-up, ready | a chase in the item's colour |
| power-up, refilling | dark, with a dim bar that grows to full at the next spawn; off once the match is over |
| no Mission Control link and no role | a slow dim amber blink (500 ms in 2 s) |

The hill screen's HELD clock counts only the time the owner scored since its capture (the owner's `hold_ms` since
then), so it pauses with the pulse. A station with a role keeps showing it when the link drops, because a HELD station plays on. `STRIP auto` returns
to the role after a bench pattern; the serial port prints `STRIP role <name>` on each change.

### Brighter: the strip on its own 5 V (`STRIPPOWER EXT`)

Tony wants the strip brighter than the Grove 5 V allows (2026-11-14). The plan is an M5Stack Unit TypeC2Grove
(U151) and a two-port power bank: three plugs, no tools.

1. The Stick's Grove port into the U151's INPUT port. M5's pin map has that port's 5 V and GND not connected, so
   the U151 cannot feed the Stick's Grove 5 V, and the Stick cannot feed the strip. Only the data line passes.
2. The strip into the U151's CH1. CH1 takes its 5 V from the U151's own USB-C (3 A at most).
3. The bank's two ports: one to the Stick's USB-C, one to the U151's USB-C. The ground is common through the bank,
   and the strip needs that shared ground to read its data. So the Stick must run from the bank, not from its own
   battery alone.

Never join the Stick's Grove 5 V to the strip's 5 V in any other way (a cut lead, a jumper). Two supplies tied
together fight, and the Stick's PMIC is the one that loses.

Then send `STRIPPOWER EXT` (saved). The frame budget rises from 300 mA to 2000 mA, with the same scaling, because many
banks share about 2.4 A across both ports (the U151 alone could give 3 A). `STRIPPOWER GROVE` is the default and the
safe mode: use it whenever the strip takes its 5 V from the Grove port. A bank that switches off at low draw needs its trickle (low-current) mode on,
or it cuts the Stick when the strip is dim. Bare `STRIP` prints `power=` and `budget_ma=`.

EXT stays saved across reboots, because a Stick on a U151 needs it on every boot. So the Stick shows it: `EXT PWR`
on the status strip (in amber), `power=ext` on the boot banner, and `strippower=ext` in `STATUS`. Before you move a
Stick's strip back to the Grove 5 V, send `STRIPPOWER GROVE`. `STRIPPIN` darkens the strip before it changes pin or
goes `OFF`.

Bench steps:

1. `STRIPPIN 9` (or `10`). The pin is saved; the default is no strip. It refuses a pin used for IR TX or RX.
2. `STRIP walk`. One white LED walks from the plug end, one step every 250 ms, and the serial port prints
   `STRIP walk <i>`. Count the LEDs; a dark strip on 9 wants `STRIPPIN 10`.
3. `STRIP auto` (the role, the default), `red`, `green`, `blue`, `white`, `teams` (four blocks, red, blue, yellow, purple), `team <0-3>`, `off`.
   If `red` shows green, the strip wants `STRIPORDER RGB` (not saved; the default is GRB).
4. `STRIPN <n>` sets the LED count (default 60, saved). Bare `STRIP` prints the pin, count, pattern and the
   estimated current.

## Toolchain

### On this WSL/Windows box

WSL cannot see USB, so every flash and serial command runs on the Windows side. `hardware/m5sticks3/tools/stick.py`
(WSL system python3) shells out to Windows programs for you; see "The fast loop" below for day to
day use. This section is the one-time setup underneath it.

1. Install the M5Stack board core and M5Unified once, using the Arduino IDE's own bundled
   `arduino-cli.exe` so your own Arduino config is not rewritten:

   ```
   CLI="/mnt/c/Users/<you>/AppData/Local/Programs/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe"
   URL=https://static-cdn.m5stack.com/resource/arduino/package_m5stack_index.json
   "$CLI" core install m5stack:esp32@3.3.9 --additional-urls $URL   # has the m5stack_sticks3 board
   "$CLI" lib install M5Unified@0.2.21 M5GFX@0.2.28 WebSockets@2.7.2
   ```

   These are the versions in `toolchain.json`. `stick.py compile` and `stick.py flash` refuse any other installed
   version (OP3), because the IR receiver, the LED and the screen simulator depend on them. To upgrade, change
   `toolchain.json` in its own commit and bench the Stick.

2. `stick.py compile` and `stick.py flash` stage the sketch to
   `%USERPROFILE%\brx-sticks3\m5sticks3` before building, because the Windows `arduino-cli` cannot
   build from a `\\wsl.localhost` path. The Windows paths are constants at the top of `tools/stick.py`
   (`CLI_EXE`, `WIN_PYTHON`, `STAGE_DIR_WSL`, `STAGE_DIR_WIN`); set them for your account. The FQBN is
   `m5stack:esp32:m5stack_sticks3:PartitionScheme=default_8MB,CDCOnBoot=cdc`: `default_8MB` gives a
   3 MB app partition (BLE plus M5Unified does not fit the 1.2 MB default), and `CDCOnBoot=cdc` is
   required or the upload cannot find the port.
3. The factory firmware ignores a software reset. The first flash after factory firmware needs
   download mode: hold the Stick's small side button while plugging in USB, then unplug and replug
   without the button. Later flashes do not need this.
4. The USB-C cable must carry data. A charge-only cable drops the Stick from the port list while
   its screen stays lit.
5. On Windows the port is a `COM` number; find the Stick by its vendor id `0x303a`, not by number
   (`stick.py ports` does this for you).

### In CI

`.github/workflows/stick-firmware.yml` compiles the sketch on every change under `hardware/m5sticks3/`, with the
versions in `toolchain.json`: the flashed build, then the `--revive-on` build. It runs `tools/ci_compile.py`, which
reuses `stick.py`'s pins, staging, flags and toolchain check. It proves the sketch compiles, not that it works on a
Stick.

### On a Mac

No Mac-specific bench notes exist yet for the Stick. `docs/mac-dev-runbook.md` does not cover it.
Expect the Mac's own `arduino-cli` to see the Stick directly over `/dev/cu.usbmodem*`, with no
staging step, since macOS has native USB access; the FQBN, core, and library versions above should
still apply. Confirm this the first time a Stick is flashed from a Mac.

## The fast loop

Run everything through `hardware/m5sticks3/tools/stick.py` (WSL system python3; it never imports
`pyserial` or `bleak` itself, and shells out to Windows Python for anything that touches USB or
BLE). `stick.py ports` is the only subcommand safe to run without a Stick plugged in.

| command | does |
|---|---|
| `stick.py ports` | list COM ports with vid/pid/serial; labels the Stick and the two IR-rig boards |
| `stick.py compile [--revive-on]` | stage the sketch and run `arduino-cli compile`; prints the size line. `--revive-on` builds with the post-MVP revive feedback on (`BRX_REVIVE_FEEDBACK=1`, a build property): a compile check, `flash` always builds the default |
| `stick.py flash [--port COMn]` | stage, compile, and upload to the auto-detected Stick port |
| `stick.py cmd <secs> [cmd ...]` | send serial commands, print every line for `secs` |
| `stick.py status` | send `STATUS`, print its fields parsed out |
| `stick.py raw <secs>` | toggle RAW on, capture for `secs`, summarise with `rawscan.py` |
| `stick.py ble [secs]` | scan BLE adverts for `secs`, list every service UUID heard |
| `tools/sercmd.py COM<n> <secs> [cmd ...]` | what `cmd`/`status`/`raw` delegate to: open the port with DTR/RTS low, send each command, print every line for `secs` |
| `tools/blescan.py [secs]` | what `ble` delegates to |
| `tools/rawscan.py < capture.txt` | what `raw` delegates to: a DIAGNOSTIC summary of RAW bursts (mark/space ranges, sync length, a labelled CANDIDATE word). Never a decoder; see "Diagnostics" below |

Use `sercmd.py`/`blescan.py`/`rawscan.py` directly only when you need something `stick.py` does not
wrap yet. Do not write ad-hoc scripts for a bench step; see the
[`m5stick-bench` skill](../../.claude/skills/m5stick-bench/SKILL.md) for the session method.

## Serial commands (115200)

The capture and emit line formats are the DevKitC rig's, so `mcp/tools/native_capture.py` and the
`ir_emit.ino` one-liners work unchanged.

| command | does |
|---|---|
| `r` / `s` / `c` | toggle the RAW dump / print frame count / clear, as `ir_capture.ino` |
| `RAW ON` / `RAW OFF` | set the RAW dump explicitly (what `stick.py raw` sends; the bare `r` is a toggle, and RAW is on at boot) |
| `SELFTEST [bits]` | loop the Stick's own LED into its own receiver: send one word, wait for the echo, print RAW plus decode, and `SELFTEST PASS` or `FAIL`. Defaults to the current beacon word when `bits` is omitted. Never feeds ownership. **Bench to confirm** what a PASS means here: M5 asks for 30 cm between sender and receiver, so a FAIL at millimetre range may be overdrive, not a fault |
| `TX <bits>` · `TXN <n> <bits>` · `AUTO <bits>\|OFF` · `PING` | as `ir_emit.ino` |
| `STATUS` | mode, owner, per-team charges, captures, advert seq and count, words heard, settings, the live UUID |
| `MODE BRIDGE\|HILL` | ownership mode, persisted. Resets the point |
| `ID <n>` · `GAME <n>` | advert bytes 6-7 and 13, persisted; a republish follows |
| `TXPIN 46\|9\|10` | onboard LED or either Grove signal pin, persisted; refuses to double as the RX pin |
| `RXPIN 42\|9\|10` | onboard receiver or either Grove pin, persisted; refuses to double as the TX pin. An internal pull-up is enabled on a Grove pin (see "External IR receiver" below). The `STATUS` RX line names the active pin |
| `STRIPPIN 9\|10\|OFF` · `STRIPN <n>` · `STRIP [pattern]` · `STRIPPOWER GROVE\|EXT` · `STRIPORDER GRB\|RGB` | the LED strip: pin, count and power mode (saved; EXT only with the strip on its own 5 V), the role (`auto`, the default) or a bench pattern (`off`, `red`, `green`, `blue`, `white`, `walk`, `teams`, `team <0-3>`), byte order (not saved). Bare `STRIP` is read-only status. See "LED strip" |
| `BL <n>` | screen brightness 0-255, not persisted; bench-only, for A/B-ing the backlight-PWM noise against the receiver (`BACKLIGHT_DIM 60` is the shipped idle level) |
| `RESET` | neutral, charges cleared |
| `PLAYERS` | read-only: every player the station hears (RSSI raw/median/EMA, threshold, near/present, age) and the revive count |
| `PLAYERS STREAM <s>` | read-only: repeat `PLAYERS` every 250 ms for `s` seconds (max 120), from loop(), non-blocking |
| `PMIC` | read-only: the side-button lock registers (0x49/0x4A bit0, 0x49 bit7 DL_LOCK), the wanted lock and whether the read-back confirmed it |
| `REDEPLOY` | bench: show the green REDEPLOY flash now. Only with revive feedback on (post-MVP, `presence.h`); off, the command does not exist |

Every received burst except the Stick's own echo prints `RAW n edges=.. us=[...]`, `DECODE bits=..
val=...`, and on a complete word (exactly 25 bits; a 26-bit frame is discarded, because an inserted
segment shifts every field and can still pass both parity tests) `SHOT player= team= dmg= proto=
crit= parityOK= genuine=`. `parityOK` is the gun's own test (Z0 != Z1); `genuine` is the odd/even
rule every real BRX frame carries, and ownership only moves on words that pass both, so a corrupted
word cannot credit the wrong team. An ownership change adds `OWNER team=..`, every BLE republish
adds `ADVERT <uuid> seq=..`, and a BRIDGE that loses its beacon prints `ADVERT withdrawn`.

### The two modes

**BRIDGE**: the Stick sits in the grenade's beacon cone and repeats what the grenade says. `proto=15
mag=8` carries the owner in its team bits, team 2 meaning neutral. `mag=50` is the capture word,
~50 ms after the shot, and its team bits are the NEW owner: ownership moves on it at once and the
advert's rising bit shows for 1.5 s; the next beacon, ~5 s later, only confirms. Two missed beacons
(12 s) withdraw the BLE advert, because a stale owner would look exactly like a live neutral point
on the phones; the screen keeps the last owner and says the beacon is lost. Respawn (6), boot (56)
and was-neutral (53) never touch ownership. Shots are ignored: the grenade is the authority.

**HILL**: the Stick is the hill. `proto=0` shots add their magnitude to the shooter's team; when the
attacker's total reaches the holder's total the point flips and the winner holds the total it took
to win. That is the **PROVISIONAL** rule from 2026-09-10 (F76 still open on the currency), and it
lives in one function in `control_point.h` so it can change without touching anything else. The
hill emits the grenade's own beacon word every 5 s so stock guns react to it, and on a flip it sends
the grenade's capture word once. See `docs/ir-callouts.md` for the general rule this follows: one
word per event, sent once, from the device where it happened (S57). The advert's value byte is the
holder's share of all charge, 0 to 100.

Both modes advertise `role 1, kind 5 (control), id, team (255 = neutral), state bits (held 1, rising
4), value, seq, game` as one 128-bit service UUID, non-connectable, republished at once on an owner
or state change and at most once a second on a value-only change.

## Mission Control link (H8)

**Status: built 2026-09-24 and flashed.** The respawn station and the pickup are proven: a gun respawned at a Stick
and Mission Control counted it (2026-09-24), and a Stick pickup worked online and offline (sitting B, 2026-09-25; H9
closed). HELD mode as a whole is still bench pending (`docs/release-1.0.md`). Open Stick work lives in `docs/FOLLOWUPS.md`.
The host tests are `test/test_link.cpp` and `test/test_ui.cpp`.

The Stick is a Wi-Fi utility node exactly like a phone in the `utility` role (`docs/spec/utility.md`
§5g): it says `hello {node_id, node_type:"utility", app_ver, platform:"esp32", seq_next:0}`, takes
`welcome`'s `node_key`, and MC arms it with the same `station_config` a phone gets. It never binds a
gun, never acks a config, and keeps `seq_next: 0` forever (a station emits no persisted facts). The
pure link/parsing/scheduling logic is `station_link.h` + `json_lite.h`; the operator's on-device
buttons are `station_ui.h`; the Arduino plumbing (Wi-Fi, mDNS, the WebSocket, BLE claim-scanning,
Preferences) is `mc_link_glue.h`.

**Discovery (F642, `mc_discovery.h`, §5g.3).** A Stick has no camera to scan MC's QR, so it tries four doors
in order while it looks for MC. First, the typed `MC <ws-url>`, saved beside the Wi-Fi credentials: three
failed dials, then one a minute (a new `MC` command gives it priority again). Second, the last LAN MC that
welcomed this Stick (NVS `mc_last`): two dials. Third, mDNS (`_openbrx._tcp`, an async query polled each loop)
for 20 s. Fourth, a scan of the Stick's own /24 for TCP port 8766: non-blocking lwIP connects that send nothing,
at most 4 open and 20 a second, 600 ms each. A host that accepts is dialled and adopted only on a welcome; a
failed one resumes the scan. The scan is skipped (and restarts from the first address next cycle) while the station counts a live game (a live hill, or MC's A58 match
lock), because its probes share the radio with the BLE presence scan. A cycle with no MC rests 30 s, then starts
again. A refused TCP connect ends a dial at once, and the Stick then stops the library's own redial (each try can
block `loop()` for 5 s); an 8 s deadline ends a dial to a host that accepts TCP but never welcomes. Why three
Sticks never joined MC on 2026-11-01 is not confirmed: check it on the bench. The scan finds an MC that mDNS cannot reach, such as WSL behind a Windows
`netsh portproxy`. The last good MC is saved only as a plain `ws://` private IPv4 URL, never a tunnel or a
hostname, and never the typed URL. **Every door is LAN-only**: a typed `MC <ws-url>`
means the MC's LAN address (`ws://<lan-ip>:<port>/ws`, from the console or the QR). Pointing it at
A28's public backhaul URL will not work: that tunnel enforces a join secret
(`envelope.py`'s `via`/`secret`, contracts.md §5), and this firmware never sends one -- it only ever
dials the plain LAN socket a phone on the same Wi-Fi would use.

**Serial commands** (in addition to the ones above):

| command | does |
|---|---|
| `WIFI <ssid> <pass>` | add a network to the saved list and join it now. The same SSID replaces its password. Up to 4 networks, newest first; a fifth drops the oldest |
| `WIFI LIST` | print the saved network names, newest first, and which one is joined. It never prints a password |
| `WIFI FORGET <ssid>` | remove one saved network. When it is the joined one, the Stick joins another saved one; when it is the last one, the Stick is not configured (the typed MC address stays) |
| `MC <ws://lan-ip:port/path>` | save and dial the typed MC LAN address |
| `WIFI CLEAR` | erase every saved network, the typed MC address and every last good MC |
| `LINK HELD` \| `LINK MUSTER` | the association mode (§5g.4), persisted. `HELD` (the default when nothing is saved, `boot_assoc_mode`) stays linked and reconnects; `MUSTER` drops Wi-Fi for the match once armed |
| `LINK OFF` | drop the socket and Wi-Fi association now |
| `LINK RECONNECT` | clear the MUSTER drop's latch (below) and rejoin Wi-Fi -- the operator action that brings a Stick back to the table between matches |
| `ACTIONS ON` \| `ACTIONS OFF` | whether `station_action` (RESET, CLAIM's report) is sent to MC at all, persisted, **default ON** since MC accepts it (A56); `ACTIONS OFF` for an older MC -- see "RESET" below |
| `STATUS` | gained a second `LINK ...` line: link state, mode, ACTIONS, whether a MUSTER drop is latched, node_id, `wifi=` (the network joined or being joined), `wifi_saved=` (how many networks are saved), and the current assignment |

**Saved networks** (`wifi_networks.h`, host test `test/test_wifi_networks.cpp`). A Stick saves up to 4 networks,
so it can move from the home Wi-Fi to the field router without a USB cable. With one network saved, it joins
that network as before. With more, each join starts with a Wi-Fi scan, and the Stick joins the saved network
with the strongest signal. When no saved network is visible (a hidden SSID), it tries each in turn. A lost
network is found again the same way: every 10 s retry scans again, so the Stick falls back to another saved
network. A joined Stick does not move to a stronger network by itself. **The last good MC is per network**:
each network keeps its own, because an MC address on one LAN means nothing on another. The typed MC address is
one for all networks. A `WIFI` command clears the saved station config and hill as before; a move between
saved networks by the Stick itself keeps them. The firmware update keeps a Stick's one saved network: the first boot
moves the older keys `ssid`, `pass` and `mc_last` into the list and removes them. A downgrade to an older
firmware therefore starts with no network saved: type `WIFI` again. A network typed on the older firmware is
not kept after the next upgrade either (the list wins): type it again on the new firmware. When every saved network was tried and none
held, the cycle starts again, so a wrong password on the strongest network does not block the others, and a
hidden SSID gets its turn. An SSID with a space cannot be typed (the space ends the SSID),
and an open network named `LIST` or `CLEAR`, or a network named `FORGET`, cannot be added.

**The two association modes** are carried end to end: `apply_station_config()` (`station_link.h`)
decides, on every game-byte edge under `MUSTER` -- **including the very first arm after boot**
(polish round 2: there is no separate "armed but not yet live" phase a station can observe, so
0 -> N counts as a new match exactly like N -> N+1 does). The decision LATCHES as
`dropped_for_match()`: the glue drops the socket once, and its own Wi-Fi reconnect kick then
refuses to re-associate while the latch holds (polish round 2 fixed a real bug here -- the kick
used to undo the drop on the very next `loop()` tick). A running station's known match deadline clears the latch and rejoins automatically. A lock expiry alone cannot prove the match ended. Untimed stations stay offline until `LINK RECONNECT` or three quick B clicks. `LINK OFF` stays off. `HELD` never sets the latch at
all. Neither mode ever discards `node_key` or the current assignment on a drop.

**The powerup station (A56, `docs/spec/powerups.md`).** `station_config.item`
(`{kind, weapon_id?, charges?, amount?, spawn_every_s, first_at_s, name, color}`) and
`station_update {id, available, next_spawn_in_ms, reset?}` are parsed and stored. SELF-SPAWN
(`PowerupSchedule` in `station_link.h`) counts its own local clock down to the next spawn and flips
itself available at zero -- a lost MC link never freezes it, and polish round 2 fixed a real bug
where the ticking (and the CLAIM scan below) were wrongly gated on the link being `ASSIGNED`, so any
drop froze both; both now run off the persisted assignment alone
(`StationLink::has_powerup_assignment()`). Every `station_update` re-anchors the clock, MC being
authoritative whenever it is reachable -- except that **a station which has locally awarded the
current spawn refuses a bare `available:true` for it** (polish round 2, brx5): accepted only when
`reset:true` (an explicit operator RESET, which still respects MC's own fixed schedule) or when the
update's own implied next spawn is at least half a `spawn_every_s` interval past the awarded instant
-- otherwise it is a stale echo of the claim that already happened, and applying it would silently
un-claim an item a player is legitimately holding.

**F374: a powerup arm starts unknown, not available.** Like the phone station (`app/src/powerup.js`), a
new arm advertises all-zero (state 0, value 0, taker 0), awards no claim and shows PICKUP_EMPTY until
MC's first `station_update`, which MC sends at START and which anchors `first_at_s`. Under `MUSTER` a
powerup keeps Wi-Fi up for that update while MC is live, with no timeout (after a restore too, so a
reboot in LOBBY still hears START). If MC goes out of reach first (a blip, or the operator carries the
Stick out before START, as the placement flow in `docs/spec/utility.md` does), the Stick falls back to
available at once. Once Wi-Fi itself is lost it rejoins for `MUSTER_WAIT_OFFLINE_MS` (60 s), then takes
the drop; with Wi-Fi up it keeps waiting, so a Stick whose MC restarts in LOBBY still hears START. **The
limit:** a Stick that leaves Wi-Fi before START, or restarts offline mid-match, offers its item before
`first_at_s`, because it has no anchor.

**CLAIM** (`ClaimGate`) scans for a player phone's own advert (role 2, state bit 4 `claiming`, bit 5
`claim_ready`, `value` = the target station id, `id` = the claimant's player_num). A ready claim
can arrive at any signal strength. The Stick waits 100 ms after the first ready advert, then awards
the first ready player it heard. Only adverts received in the same millisecond tie by lower player_num. The phone counts the player's dwell. The advert then
carries `state 0` (taken),
`value` = seconds to the next spawn (capped 255), and the new byte 15 `taker` (the winner's
player_num, 0 = none); `state 1` (available) is always `value 0`. A won claim is reported
best-effort as `station_action {id, action:"taken", player_num, t}` (contract A56, `docs/spec/contracts.md`). The BLE callback only records claim candidates. The loop awards after the short window and enqueues
(`PendingActionQueue`, bounded at 8, the newest report per spawn instant replacing any older one for
the same instant); `mcLoop` is the only place anything is ever sent, draining the queue once per
tick while a socket is live (still gated by `ACTIONS`, below). F453 (A90): a sent report stays queued until MC's
`action_ack` names its envelope id; the Stick resends it under the same id every 2 s of connected time, and drops
and counts it after 5 sends with no ack.

**Buttons and RESET.** Once Wi-Fi has ever been configured (the first `WIFI` command, ever, even across a reboot),
the Stick's two buttons become OPERATOR controls; players never press anything. The current map is the table in
"Buttons and power" below: B held 2 s, then held again within 5 s, sends `station_action {id, action:"reset", t}`
and changes nothing locally. The station changes only when MC answers (a powerup's answer is `station_update
{available:true, ...}`, which clears a shown `taker`). With no MC link, or with `ACTIONS OFF`, the screen says
RESET NEEDS MISSION CONTROL.

**ACTIONS gate.** MC accepts `station_action` since A56 landed (`f3fe3cf6`), so `ACTIONS` defaults to
**ON**. An older MC (before A56) counts the kind toward its per-socket malformed-frame quarantine, so set `ACTIONS OFF`
against one. With it off, RESET and a CLAIM's "taken" report are never sent to MC, though RESET's
local confirm flow and a CLAIM's local award (the advert's `taker` byte) still work the same.

**Getting the legacy toggle back.** With the buttons repurposed, `MODE BRIDGE|HILL` over serial still
works exactly as before (it is not gated on the link at all) -- that is the only way to reach it once
any `WIFI` command has ever been given, since Wi-Fi credentials persist across reboots and the `WIFI CLEAR` serial command erases them and returns the Stick to the pre-H8 NOT-CONFIGURED
state. `LINK OFF` only drops the current socket and association.

**THRESHOLD.** `0` in `station_config.threshold` (or the key absent) means the Stick default for that kind.
A `powerup` uses -45 dBm (`contract::STATION_DEFAULT_THRESHOLD_DBM_STICKS3_POWERUP`, F434, Tony 2026-09-28): at -57 a Pixel 5 about
3 m away claimed on every item respawn (it read -50 to -55 there; about -40 at 30 cm); bench 4.11 tunes it.
Every kind except `control` and `powerup` uses -57 dBm (`contract::STATION_DEFAULT_THRESHOLD_DBM_STICKS3_RESPAWN`). A `control` hill uses
-78 dBm (`contract::STATION_DEFAULT_THRESHOLD_DBM_STICKS3_CONTROL`, Tony 2026-09-25 -75, then 10% larger 2026-10-17, UNPROVEN): sitting B, 2026-09-25, Stick-side PLAYERS STREAM
medians were -43 touching, -64 at arm's length, -77/-81 at about 5 m (two phones), and -78 to -87 down the
hall, still present at -80. -80 reached past 7 m, so Tony set -75 for a 5-7 m target. Take clean 3 m
and 7 m readings. MC's nonzero value overrides the Stick default. A defaulted control hill still advertises
-57 in byte 14 because phones measure the Stick about 25 dB louder than it measures them.
An explicit MC threshold or the first on-station RADIUS edit also sets byte 14 to that threshold.
The separate -57 advert value applies only while the hill uses its unedited default.

**Proven on the bench:** the MC link, the respawn station and the pickup, online and offline (2026-09-24 and
sitting B, 2026-09-25); the button holds and the A + B force restart (2026-09-24); every station screen, lit (F333).
Open Stick work lives in `docs/FOLLOWUPS.md`. `SCAN_PERIOD_MS`,
`SCAN_WINDOW_S` and `SCAN_WINDOW_UNITS` in `mc_link_glue.h` are still first guesses. The `available:true`
refuse/accept rule mirrors `app/src/powerup.js` and is held to it by `app/test/fixtures/powerup-station-cases.json`.

**Bench steps (Tony's):**

1. Flash (`stick.py flash`), then `stick.py cmd 5 "WIFI <your-ssid> <your-pass>"` (quoted: each argument goes out as its own serial line) and confirm it joins
   (`STATUS` shows `LINK state=LOOKING FOR MC` or better). Add the field router the same way (a second `WIFI`
   command). The Stick tries the network just typed at once; when that router is off, the next retry (within
   about 10 s) scans and joins the home network again.
   `WIFI LIST` shows the saved names.
2. Start MC on the same LAN. The Stick finds it with no typed address (mDNS, else the /24 scan); `MC ws://<mc-ip>:<port>/ws` from the QR/console is still the floor. The serial log prints `MC dial <typed|last-good|mdns|scan> <host>` for every dial.
3. `STATUS` should show `LINK state=LINKED, NOT ARMED node_id=stick-...`.
4. From MC's ITEMS panel, assign the Stick as RESPAWN or CONTROL (POWERUP/EXTRACTION/BOMB arm but
   have no player-side rule yet, §5g.5) and confirm `STATUS` shows `kind=... id=... game=...` and the
   advert UUID changes (`stick.py ble` from another device).
5. For a POWERUP: arm it with an item, confirm the advert reads all-zero (state 0, PICKUP_EMPTY) until
   MC sends its first `station_update` at START (F374: `available:false` with the countdown to
   `first_at_s`, so state 0 with a value), then confirm the advert shows state 1 (available) at the spawn, then
   claim it from a player phone and confirm state flips to 0 with a plausible countdown in `value`
   and the taker's player_num in the last byte.
6. Try the `LINK HELD` default vs `LINK MUSTER` and watch whether the advert stays live at go-live.
   Under `MUSTER`, confirm `STATUS` shows `dropped_for_match=1` right after the drop, that the Stick
   does NOT rejoin Wi-Fi on its own, and that `LINK RECONNECT` is what brings it back.
7. (ACTIONS is on by default.) Hold B once (arms RESET) and again within 5 s (sends it) and confirm MC saw it
   (once MC accepts the kind); with `ACTIONS OFF` confirm nothing reaches MC either way
   and the screen still says RESET NEEDS MISSION CONTROL. Short-press A and confirm it only pages,
   never arms a reset.

## Firmware architecture

| file | what |
|---|---|
| `m5sticks3.ino` | the Arduino wrapper: RMT receive on G42, RMT transmit with a hardware 38 kHz carrier, NimBLE advert, M5Unified display and buttons, Preferences |
| `brx_ir.h` | pure C++: pulse durations to bits to fields, and back; the measured timings; the parity rule |
| `brx_advert.h` | pure C++: the 16-byte advert and its UUID string (+ the A56 `taker` byte and its reverse decoder), an exact port of `app/src/beacon.js encodeUuid`; the republish policy from `control.js` |
| `control_point.h` | pure C++: the bench BRIDGE and IR HILL ownership state machines |
| `presence.h` | pure C++: the Bluetooth stations -- player presence, the presence hill and the revive count, ports of `beacon.js`/`control.js`/`utility.js` |
| `contract.gen.h` | GENERATED, never hand-edit: the shared constants and tables from `mcp/brx_mcp/mc/types.py` (namespace `brx::contract`), written by `mcp/tools/gen_contract.py` |
| `json_lite.h` | pure C++: a tiny tolerant JSON reader/writer for the M-NET envelope bodies (H8) |
| `station_link.h` | pure C++: the MC link state machine, hello/status builders, station_config/station_update/control parsers, the powerup self-spawn schedule, and the CLAIM award logic (H8, A56) |
| `station_ui.h` | pure C++: the operator button state machine (page / RESET confirm) and the `station_action` builder (H8) |
| `station_screen.h` | pure C++: the screen MODEL -- state -> ScreenSpec, plus `HomeNav` (idle timeout / go-home). See "Screens" below |
| `station_render.h` | Arduino-only: draws a ScreenSpec with M5GFX into an off-screen `M5Canvas`. See "Screens" below |
| `mc_link_glue.h` | Arduino-only: Wi-Fi, mDNS, the WebSocket to MC, the shared BLE player scan and the 250 ms hill/revive tick, Preferences -- the plumbing on top of the headers above (H8) |
| `test/test_core.cpp` | host tests for `brx_ir.h`/`brx_advert.h`/`control_point.h` |
| `test/test_link.cpp` | host tests for `station_link.h`/`json_lite.h`, plus a golden-dump mode `mcp/tests/test_utility_esp32.py` uses to drive MC with the exact JSON this firmware builds |
| `test/test_ui.cpp` | host tests for `station_ui.h` |
| `test/test_screen.cpp` | host tests for `station_screen.h` |
| `test/test_presence.cpp` | host tests for `presence.h` |
| `test/test_presence_cases.cpp` | `presence.h` against `app/test/fixtures/presence-hill-cases.json`, the case file the phone and the stage also run (`docs/spec/utility.md` §3) |

All run under `mcp/tests/test_sticks3_core.py` when `g++` exists. The pure headers never include
Arduino, so the logic is tested on the laptop and the sketch + `mc_link_glue.h` are the only plumbing.
Keep it that way.

**BLE advert.** The advert is 16 bytes: a 4-byte magic, a version byte, then role, id (2 bytes),
kind, team, state, value, seq, game, an RSSI threshold, and a pad byte, rendered as one 128-bit
service UUID string. It is an exact port of `app/src/beacon.js`'s `encodeUuid`, so a phone HUD
decodes a Stick the same way it decodes a phone station. The republish policy (`AdvertPolicy`)
republishes at once on an owner or state change, and at most once a second on a value-only change,
bumping `seq` every time so a scanner can tell fresh from stale.

**IR receive.** RMT on G42, 1 us ticks, a 3 us hardware glitch filter (the ceiling of the 80 MHz
filter clock; see docs.espressif.com's RMT reference), a 20 ms idle threshold, and a 128-symbol
buffer split across 3 memory blocks (matching M5's own StickS3 IR example). Decode is strict: the
leading mark must land within 1800-2200 us to count as a sync, and a mark longer than 750 us reads
as a 1 bit. The genuine-parity check is the odd/even rule every real BRX frame carries, on top of
the gun's own Z0/Z1 test. **Bench to confirm:** whether this buffer and filter setup is enough
headroom for a full word plus the glitch fragments F314 has shown on real bursts.

**IR transmit.** RMT with a hardware 38 kHz carrier at 33% duty (matching both M5's and Espressif's
own examples, not the DevKitC rig's 50% LEDC carrier). After every transmit the sketch rebuilds the
whole RX channel (`rmtDeinit` then re-init) rather than just re-arming it: a bare re-arm failed on
first bring-up with `rmt: rmt_receive(401): channel not in enable state`, which is a known, open,
unresolved upstream bug on the ESP32-S3 (espressif/esp-idf#17811).

**Echo filter.** The onboard LED and receiver are millimetres apart, so the sketch drops any
received word that matches what it just sent within 150 ms of sending it, to stop self-hearing.

**External IR receiver (bench 2026-09-24, F314).** The onboard receiver (G42) hears an ordinary TV remote fine,
so its optics and RMT path are sound, but it does not decode BRX-style IR from a gun or an emitter at any
distance tried. `RXPIN 9` or `RXPIN 10` moves receive to a Grove pin for an external 38 kHz receiver (a VS1838B
or similar); the firmware enables an internal pull-up on that pin, because the receiver's own pull-up is weak
enough that the Stick's pin state can drag it low. A VS1838B wired this way, sharing 3.3 V power with another
receiver already on the bench, decoded 3 of 3 real gun shots at 1 m as whole 25-bit words.

**M5Stack Unit IR (U002), bench 2026-10-24.** On the StickS3 Grove port the U002 sends on G9 (`TXPIN 9`) and receives on G10 (`RXPIN 10`). `TXPIN 10` gave 0 bursts to the rig receiver at 30 cm, `TXPIN 9` gave 10/10. Unlike the onboard receiver, the U002 receiver decodes real BRX gun shots: 30/30 words at 1, 2 and 3 m, with fabric over the receiver giving 0. On a MacBook, opening the serial port restarts the Stick (STATUS showed boots=14 and uptime_s=1 after a read), so AUTO is lost when the port closes: keep a sercmd session open for AUTO.

Safe standalone wiring (not yet built): power the VS1838B's VCC from a Grove pin driven HIGH at 3.3 V (the part
draws about 1 mA and runs on 2.7-5.5 V), OUT to the Grove RX pin with the internal pull-up, GND to the Grove
black wire. Leave the Grove port's red 5 V wire unused. **Warning: never power a VS1838B from the Grove port's
5 V rail while its OUT pin sits on a Stick GPIO.** That puts 5 V on a 3.3 V pin.

## Screens

`mockups/render.py` is **the design of record** (Tony approved it 2026-09-24): every screen, its
exact copy, and its layout grid (status strip / main block / hint bar) live there first, rendered
with Pillow so they can be reviewed as PNGs before any firmware is touched. `station_screen.h` is a
pure, host-tested model of it: a state -> `ScreenSpec` function (which screen, its words, colour
roles, progress values, hint bar text, status-strip flags), tested by `test/test_screen.cpp` the same
way every other pure header here is. `station_render.h` is the other half, Arduino-only: it draws a
`ScreenSpec` with M5GFX into an off-screen `M5Canvas`, pushed once per paint
(`m5sticks3.ino`'s `paintFromModel()`).

**Fonts.** M5GFX ships no condensed bold font; the closest built-ins are the Adafruit-GFX
"FreeSansBold" family at four fixed sizes (9/12/18/24 pt) -- bold, but not condensed, so a long word
sits wider on the Stick than in the mockup. So `fitCenterText` never draws text wider than its box:
at each size (the caller's, then smaller ones down to 9 pt) it tries one line, then two lines where
the layout gives it the height, then a documented short form ("MC" for "MISSION CONTROL"), and last
cuts the text to the width (the screen gate fails on any cut). A stats value that would reach its
label drops to the small label font first, so it stays whole ("PICKUP - PLASMA RIFLE"), and only
then shortens to the part after a comma ("NOT ARMED"). Converting the repo's own Saira Condensed TTF to a VLW or
u8g2 font is a follow-up, not done here.

**Redraw policy.** `loop()` redraws on a real change (`displayDirty`, the same flag every other
handler here already sets) or at least every ~250 ms (4 Hz), so a countdown (a pickup's NEXT SPAWN, a
RESET confirm's draining timeout bar, the JOINING dots) still moves. Every screen is drawn into the
canvas and pushed once, never straight to the panel, so drawing never competes with IR receive (RMT
is hardware-buffered) or the Wi-Fi/BLE loop.

**Screen brightness.** `m5sticks3.ino`'s `loop()` (not the pure model) drops
`M5.Display.setBrightness()` from 120 to 60 after 30 s with no real event (a button press or a state
change such as a pickup or a capture), and wakes back to 120 on the next one.

**Home.** The operator can always get back to the live gameplay screen without a restart
(`station_screen.h`'s `HomeNav`, host-tested): 20 s with no button press returns home by itself, and
a 1 s hold of A goes home at once from anywhere, cancelling an open RESET confirm on the way. Neither
gesture changes any station state -- see "Buttons and power" below.

**Could not match render.py exactly:**

- HILL_CAPTURING and HILL_CONTESTED: only the Bluetooth hill reaches them. CAPTURING names the team
  whose bar it is with a verb render.py does not have: CAPTURING (rising), LOSING (its bar is
  draining) or STALLED (part built, nobody on it). A held point whose owner tops it back up stays
  HELD. The small lines under NEUTRAL and CONTESTED say STAND HERE TO CAPTURE and TEAMS ON THE POINT,
  since this hill counts bodies, not shots. The bench IR hill still never emits either screen.
- RESPAWN: OWNED shows the team and RESPAWN on the team colour, with no kicker (the revive count
  and REDEPLOY flash are post-MVP, see "Bluetooth stations"); a station for any team (team 255) shows ANY TEAM in the neutral colour. IDLE is shown only when the advert is down, and says ADVERT DOWN
  rather than render.py's AWAITING ASSIGNMENT. An extraction/bomb assignment shows the generic
  ASSIGNED screen.
- PICKUP_EMPTY: not a globally-exhausted item (nothing in `StationItem`/`PowerupSchedule` tracks
  that). F374: it means the station is armed but MC has never sent a `station_update` for it, so the
  schedule is UNKNOWN (`PowerupSchedule::known()` false): waiting for MC's first `station_update`,
  sent at START.
- PICKUP_OVER: F386 for a pickup, the same rule the hill already had -- an END/recap/RECALL
  (`ends_in_ms:0`) or a passed match deadline (`StationLink::powerup_ended()`) freezes the schedule
  into MATCH OVER, whatever it was doing (unknown, ready or taken), stops the countdown and refuses a
  claim; only a new game/kind/id or a config carrying a fresh START clears it. render.py has no scene
  for this state either. This freeze is RAM-only (no NVS write, by design -- the flash-write
  budget): a Stick that reboots after MATCH OVER comes back showing the pickup live again, and stays
  that way until MC's next `station_config`. A Stick that is still on Wi-Fi gets that config as soon
  as it reconnects (`ends_in_ms:0` again, in MC's recap), so the window is short; a Stick that
  reboots out of Wi-Fi range stays live until it reconnects. `test_pickup_restore_after_end_does_not_pin_match_over`
  (test/test_link.cpp) pins this so a future change is deliberate.
- SETTINGS: not wired to any button flow yet (`ID`/`GAME`/`TXPIN` stay serial-only); the renderer
  exists, `compute_screen()` never produces it.
- A welcomed-but-not-yet-armed link (MC found, no `station_config` applied yet) shows LINKED /
  ASSIGN ME IN MC (`SCR_LINKED_WAITING`); render.py has no screen for that state.
- `hold_time`/`next_spawn` both go through one canonical m:ss formatter (`format_mmss`: minutes
  unpadded, seconds zero-padded); render.py's own scene literals hardcode "04:12" vs "1:40"
  inconsistently, since render.py never defines the formatter itself.

Every pickup and hill screen was walked lit at arm's length and read clearly (F333, closed 2026-09-26); only F398's
SPAWN-screen overlap stood out.

### Screen simulator

**Rule: review the gallery before you flash any screen change.** The simulator shows which screen
the Stick picks in every state, and what that screen says, without a Stick:

```
python3 hardware/m5sticks3/sim/stick_sim.py --copy-to /mnt/c/Users/<you>/brx-stick-sim
```

Then open `%USERPROFILE%\brx-stick-sim\index.html` (or `hardware/m5sticks3/sim/out/index.html`).
Each scenario drives the real `StationLink`, `ControlPoint`, `PlayerPresence` and button state
machines with real MC messages. It maps the result through the firmware's own `build_stick_state()`
(`stick_state.h`, shared with the .ino) and `compute_screen()`. It then draws the screen with the
real `station_render.h`, compiled on the host against the installed M5GFX's sprite code, so each PNG
is pixel-exact. `sim/shim/M5Unified.h` stands in for the Arduino header. MC frames go through the real
`StationController`, and button edges go through the real `ButtonController`; the sim models only M5Unified's edge reading (F520). `mcTickPlayers` is Arduino-only, so `sim/stick_sim.cpp` copies its sequencing. The copy mirrors the scan step that switches the claim feed on, the claim decision and the hill's advert anchor. It opens no BLE window, and of the boot restore it mirrors only the config load (no saved hill or hill clock, no bench-mode branch, no erase on a bad parse).

The gate is `mcp/tests/test_sticks3_screens.py` (`cd mcp && python3 run_tests.py sticks3`). It fails
when a scenario shows the wrong kind or copy (`EXPECT` in `stick_sim.py`), or when text leaves the
screen, its band or its box, or lands on other text. It also fails when two different states draw
the same picture, or when two strings sit closer than 2 px. `KNOWN` lists accepted exceptions, each
with its reason; it is empty (the 14 screens the first run flagged are fixed). A new screen or state gets a scenario and an `EXPECT` row. M5GFX is found in the Arduino
libraries folder or `$M5GFX_SRC`; without it only the screen kinds are checked. The simulator and the
gate also build with revive feedback on (`EXPECT_REVIVE_ON`), so the post-MVP respawn screens stay
checked; the gallery shows them in their own section. Any text the fitter had to cut fails the gate.

## Buttons and power

The two GPIO buttons (A = G11, B = G12; see "Hardware and pins" above) are OPERATOR controls once any
`WIFI` command has ever been given; before that they keep their standalone bench meaning (long-press
RESET / MODE toggle) documented there.

| button | gesture | does |
|---|---|---|
| A | short press | next page: leaves the home/gameplay screen for STATS (standalone bench mode: toggles DIAGNOSTICS) |
| A | hold 1-5 s, then release | HOME, on the release: back to the live gameplay screen from anywhere, cancelling an open RESET confirm on the way. Changes no station state (`station_screen.h`'s `HomeNav`, host-tested) |
| A | hold 5 s on STATS | RANGE (F365, below). From 1 s the hint bar fills with "HOLD FOR RANGE"; letting go before 5 s is HOME |
| B | hold 2 s, then hold again within 5 s | RESET: the second hold sends `station_action{action:"reset"}` to Mission Control. Only with a station assigned: an unassigned Stick has nothing to reset, so the hold does nothing and the hint bar shows only `A: STATS` |
| A + B | hold together 7 s | FORCE RESTART, locked or not (clears the saved lock) |
| B | three quick clicks | force a rejoin after a MUSTER drop; refused while locked |
| small side button | single click | power on, or restart if the Stick is already on |
| small side button | double click | POWER OFF, even on USB power (bench 2026-09-24) |
| small side button | held while plugging in USB | download mode (first flash over factory firmware only): the screen stays dark and the internal green LED flashes, matching our own bring-up |

Source: docs.m5stack.com/en/core/StickS3, "Button Operation Instructions". The bench on 2026-09-24 confirmed the
holds (B's 2 s threshold to the millisecond), the A + B force restart and the side button on USB power
(`docs/experiment-log/2026-09.md`). Which physical key is `M5.BtnA` and which is `M5.BtnB` (the front M5 logo key and
the larger side key, per the M5 docs) is not yet recorded on our own bench.

### Battery (F693)

The Stick reads its battery voltage from the M5PM1 PMIC every 2 s (`M5.Power.getBatteryVoltage()`) and turns it
into a percentage on a single-cell LiPo curve (`battery_gauge.h`, host test `test/test_battery.cpp`). The curve
is UNPROVEN on this cell: bench P24. The first value shows after 4 reads (8 s), as their highest, so a radio sag
at boot cannot show the low-battery screen. Then a running mean and a 3-point step keep the number from
flickering. Three failed reads in a row make it unknown (-1), and the next value again waits for 4 reads. M5's own `getBatteryLevel()` is not used: on the StickS3 it maps
3.3 V to 4.1 V in a straight line, which reads a nearly flat cell (3.6 V) as about 37 %. The percentage shows in
the status strip's battery glyph and on the STATS page, rides on the status heartbeat as `battery` (MC shows
BATTERY LOW under 30 %), and the full low-battery screen takes over at 12 % or less (it also wakes a dimmed backlight, once until the battery shows above 18 %). A charging Stick reads high,
because the charger lifts the cell voltage. `STATUS` prints `battery=` (as shown) and `battery_mv=` (the raw read).

### Range, edited on the station (F365, contract A67)

Tony, 2026-09-25: "if operator notices the range is too wide during gameplay, to long hold and be able
to edit it. if within wifi range sync with MC on the change." Two decisions of his shape the gesture:
**enter RANGE by holding A for 5 s on the STATS page** (the home page's B hold stays RESET), and
**RANGE works during play only while the station lock is unlocked**. Every edit is reported to MC.

- **Gesture.** A is read as one gesture (`station_ui.h AHoldGesture`, host-tested): released under 1 s it
  is a click, released between 1 s and 5 s it is HOME, and reaching 5 s on STATS (with a station
  assigned and unlocked) opens RANGE with nothing else firing. From 1 s the hint bar fills with "HOLD FOR RANGE" only while unlocked.
- **RANGE screen.** Two fields: RADIUS (the presence threshold in dBm, with a rough distance) and
  STRENGTH (the advertising power: ULTRA LOW -18 dBm, LOW -9, MEDIUM 0, HIGH +9, the default). The lit
  panel is the one being edited; each says EDITED (an on-station value) or MC. A click = CLOSER (radius
  +3 dB, e.g. -57 to -54) or WEAKER; B click = FARTHER (-3 dB) or STRONGER; an A hold (1 s) switches
  the field; a B hold (2 s) or 10 s idle leaves (the kicker says HOLD B: DONE; a held button keeps it
  open). In RANGE a B hold only leaves, it never arms RESET. RANGE does not open while a RESET confirm
  is open, and it closes by itself when the station is released or when bench mode takes over. It also
  closes under the low-battery screen.
  The radius is clamped to -90..-40 dBm. Each step
  applies at once: presence (hill, respawn) uses it on the next tick, byte 14 of the advert
  republishes at once, and a new power restarts the advert at it.
- **Distances are rough**, and the screen says so: `station_range.h RANGE_DISTANCE_TABLE`, anchored on
  Tony's measurement (-57 dBm is about 3 m from a Stick), 6 dB per doubling of distance from there. The
  control hill uses its separate, unproven label table: -78 dBm (the default) is still about 5-7 m.
- **Sync (A67).** Every status beat carries `threshold` (applied now), `threshold_src` ("station" |
  "mc") and, only while "station", `threshold_edit_age_ms`; the same three for `tx_power`; and
  `range_edits`, the last 8 edits (seq, field, from, to, locked, age_ms), restated every beat (MC
  dedupes by seq). MC's `station_config` carries `threshold` and `threshold_age_ms` (and optionally
  `tx_power` with `tx_power_age_ms`). Per field: an on-station edit YOUNGER than MC's age stays;
  otherwise MC's value applies and the edit goes. No age = an older MC, whose value applies. No
  `tx_power` = keep the Stick's. `threshold` 0 selects the kind's Stick default. The status reports the
  threshold used by the Stick, never 0. A defaulted control advert keeps byte 14 at -57 for phone-side presence.
  With no age (an MC before A67), MC's value applies only when it CHANGED: MC re-sends the same
  config as the lock carrier and on every reconnect, and that must not undo the operator's edit. A new
  station (kind or id) starts from MC's values. A new game alone (arming the next match) keeps the
  edit unless MC's value changed, since the station and its placement are the same.
- **Offline and reboots.** The edit lives in RAM and NVS ("brxmc"/"range", written only when it
  changes), so an offline edit is reported on the first beat after reconnect. After a reboot the
  edited value comes back (onto the same station id) with its age unknown, reported as
  2147483647 ms (`EDIT_AGE_UNKNOWN_MS`), so any MC value set since wins; the edit log's seq also
  survives. A release drops the edited values, not the log. `seq` never goes down: a release, a new
  session, a new identity or a stale NVS copy cannot lower it. The one reset is an erased NVS (a
  reinstall); if NVS cannot be opened at boot, or the saved range body is there but does not parse,
  that boot keeps edits in RAM and never writes the key, so it cannot overwrite a higher seq.
- **`RANGE CLEAR` (serial).** Gives the on-Stick edit back to the platform default: drops whichever
  on-station edit(s) are standing, so the threshold and TX power fall back to MC's last explicit value
  for this station, or the kind's own platform default when MC never sent one. Refused with `ERR
  locked` while the A58 match lock is on, the same as RESET or MODE. Erases only the "range" NVS key
  (every other saved key is untouched); the edit log keeps its history in RAM (the clear itself is
  logged, like any other edit), though a reboot taken before the next edit or save restarts its `seq`
  from 1. Prints `RANGE cleared threshold=<n> src=<station|mc|default> tx=<name>`, where `src` is one
  step finer than the status beat's own "station"/"mc": "default" means MC never actually sent a value
  here at all.
- **TX power: bench-confirmed 2026-09-25.** STRENGTH moves the advert by about 9 dB: an A/B/A at 1 m
  from a player phone read MEDIUM -47.5, HIGH -39.0, MEDIUM -49.0 dBm (median of 30-50 samples each),
  consistent with the ±9 dBm spacing above. Whether `BLEDevice::setPower(level, ESP_BLE_PWR_TYPE_ADV)`
  also moves the player scan's own transmissions on this core is still unconfirmed.
- **Presence RSSI is asymmetric, bench-measured 2026-09-25.** At 1 m a player phone hears the Stick at
  about -39 dBm, but the Stick hears the phone at only about -64 dBm at arm's length under the same
  conditions. Calibrate each side's threshold from its own reading; do not assume the two links are
  symmetric, or set one side's threshold from the other side's measurement.
- **Serial.** `STATUS`'s LINK line adds `threshold_src`, `tx_power`, `tx_src` and `range_edits`
  (a count); the log prints `RANGE opened (A held 5 s on STATS)`, `RANGE threshold=... tx=... (on-station
  edit, seq n)`, `RANGE closed (B hold | 10 s idle | no station assigned)`, `RESTORED range ...` at boot
  and `# advert TX power <name> (<dBm> dBm)` when the power changes.

### Match lock (A58)

While the lock is on, a 5 s A hold on STATS shows LOCKED. It does not open RANGE. An open RANGE screen closes if the lock arrives. MC still accepts `locked: true` edits from older firmware; in RANGE a B hold leaves, it never reaches RESET.

Mission Control can lock the operator controls for a match: `station_config.lock_s` (0 to 7200 s,
absent means 0) locks them for that many seconds from receipt. A later `station_config` replaces the
running lock, and `lock_s: 0` unlocks at once. A `control{cmd:"release_utility"}` also unlocks, since a
released Stick is UNASSIGNED and has nothing to protect. The lock counts down on the Stick's own clock and
unlocks itself at zero. While it is on, a padlock shows in the status strip and:

- the B-hold RESET is refused and shows LOCKED with the time left;
- A still pages the stats and goes home (read-only);
- the serial commands that change station state or transmit IR answer `ERR locked` (RESET, MODE,
  ID, GAME, TXPIN, WIFI, MC, LINK, ACTIONS, SELFTEST, TX, TXN, AUTO with bits). These still work:
  the read-only PING, STATUS, PLAYERS, PLAYERS STREAM and PMIC; RAW ON|OFF (it changes only what
  the Stick prints); and bare AUTO and AUTO OFF (both only stop a transmit)
  (`serial_command_allowed_while_locked`, `station_ui.h`).
- the side button's single-click reset and double-click power-off are disabled in the PMIC (F332).
  Both registers are read back after every write and the write is retried each second until they
  match (every 30 s after ten failures in a row). setup() clears them first thing on every boot, and
  while locked the loop watchdog is on at 20 s (the WebSocket library can block loop() for up to 5 s
  when MC goes away), so a real hang resets the Stick and the boot clear gives the button back.

**Force restart:** hold A and B together for 7 s. After 2 s the screen counts down (RESTART IN 5);
releasing either button cancels. It works whether the Stick is locked or not, and the joint hold
never also triggers A's home or B's RESET.

The lock remaining seconds are saved to NVS when a lock starts and at most once a minute. A boot, online or offline, restores the saved lock in full (F391, Tony 2026-10-24). The Stick cannot count time while powered off, so the restored lock can run up to a minute plus the time it was off past MC's; MC's next config replaces it. A Stick switched off long after its match, then on with no MC in reach, comes back locked for the old remainder: A+B 7 s clears it. A saved lock applies only to the saved game byte. Without Wi-Fi or MC, the screen shows `A+B 7S: RESTART`; that gesture clears the saved lock. A two-hour lock makes at most 120 timer snapshots, plus one removal at expiry. Each changed MC lock config can add one write. MC detects a restart from the status heartbeat: `uptime_s` goes back to near zero and
`boot_count` goes up. The heartbeat also carries `assoc` (`muster` or `held`) and `lock_s`, the
seconds left on the lock.

**What survives a restart.** Saved in flash: the Wi-Fi credentials, the node id and key, the LINK mode
(MUSTER or HELD), ACTIONS, and the last station config MC sent (without its `lock_s`, and written only
when it changes). The match lock remaining time is also saved. The spawn timer and taker are not saved. A Stick that
restarts mid-match comes back as the same station at once, with its saved lock and a fresh schedule,
and `STATUS` shows `restored=1` until MC sends a config again. A restored Stick does not know whether the match is still
running, so even under MUSTER it tries to rejoin Wi-Fi. If MC answers, MC's current config replaces
the restored one (with the remaining lock, once MC sends `lock_s` (A58)), and the MUSTER drop waits
for MC's next `station_update` so the schedule is re-anchored first: at most 2 s, or for a powerup
until START while MC is live (F374). If not, the Stick
keeps playing the restored station. A WELCOME from a different MC session erases the saved config and
drops a still-restored assignment back to UNASSIGNED. `control{cmd:"release_utility"}` also erases
it. With no Wi-Fi SSID set (bench mode) the Stick never restores. A button
still held when the Stick boots (hands still on A+B after a force restart) is ignored until it is
released.

The PMIC side-button lock is restored at boot before Wi-Fi starts when the saved match lock is active. Setup first clears an old PMIC lock so a crash loop cannot strand the operator. Each PMIC write logs its register, value and reason. A+B held for 7 s clears the saved lock before `ESP.restart()`; MC `lock_s: 0` also clears it.

## Diagnostics

- `r` toggles the RAW dump: every burst except the Stick's own echo, as mark/space durations in
  microseconds, plus the strict decode.
- `SELFTEST [bits]` (see "Serial commands" above) is the fastest way to check the transmit and
  receive paths are both alive without a gun or a grenade in the room.
- `stick.py raw <secs>` / `tools/rawscan.py` summarise RAW bursts: mark and space ranges, the
  sync-region length, and a labelled 25-mark CANDIDATE word at a 600 us bit threshold. This is a
  **diagnostic only, never a decoder, and it must never feed ownership**: on 2026-09-23 a tolerant
  re-read of real bursts produced wrong words that still passed both parity checks. Compare a
  CANDIDATE against the rig receiver's word for the same shot; that comparison is the result, not
  the CANDIDATE alone.

## Known pitfalls

- **A broken build cache.** A compile killed half way can leave the next one failing on a missing dependency
  file (`opening dependency file ... .cpp.d: No such file`). Delete the sketch's build folder under
  `%LOCALAPPDATA%\arduino\sketches\` (the one whose files name `brx-sticks3`), then compile again; the next
  build is a cold one. `stick.py` kills the Windows `arduino-cli.exe` tree when a build passes its 30 min limit,
  so this happens only when a build is killed some other way.
- **One build at a time.** Every checkout stages into the same `%USERPROFILE%\brx-sticks3\m5sticks3`, so two
  builds at once overwrite each other. `stick.py compile` and `flash` take a lock (`~/.brx-sticks3.lock`) and a
  second run exits and names the checkout that holds it.
- **EXT_5V is off by default.** A Stick with no IR activity at all is usually this, not a wiring
  fault; see "Power" above.
- **Download mode** is needed only on the first flash after factory firmware (hold the small side
  button while plugging in USB). A later flash over running firmware does not need it.
- **Charge-only USB-C cables** drop the Stick from the port list while its screen stays lit.
- **DTR/RTS reset the S3 on open.** `sercmd.py` (and everything `stick.py` delegates to) already
  opens the port with both low; a perceived reset needs checking the DTR/RTS lines first, not a
  delay added on top.
- **Read counts (`s`, `STATUS`) in the same serial session that captured them.** Closing and
  reopening the port does not reliably preserve what the firmware remembers across a bench
  narrative; a count read cold is a different measurement.
- **The RAW-split artefact is a known rig behaviour, not a Stick bug.** A burst printed as several
  short `RAW` lines instead of one long one is the receiver fragmenting on a mid-frame gap (the
  same behaviour documented for the DevKitC rig).
- **Aim and distance.** M5 says to keep at least 30 cm between sender and receiver; closer "can
  cause bad reception" (docs.m5stack.com/en/arduino/m5sticks3/ir_nec). Separately, a 38 kHz
  receiver in this class needs a gap after a burst of more than 5 times the burst length once the
  burst passes about 70 cycles (Vishay's TSOP382 datasheet, vishay.com/docs/82491/tsop382.pdf).
  BRX's ~2 ms sync is about 76 cycles at 38 kHz, and its own gaps are only ~500 us, so BRX frames sit
  right past the point where this class of receiver is documented to need a much longer recovery
  gap than BRX provides. That is a plausible, datasheet-grounded explanation for why the onboard
  receiver distorts BRX frames at close range; it is not proven root cause.
- **An intermittent ~650 Hz stream of about 144 us pulses** appeared during bring-up. Its source is
  unproven.
- **Never flash a BRX gun or headset with this tool.** `stick.py` and its FQBN target the StickS3
  only. The repo's hard rule stands: stock BRX firmware is never modified; all gun control stays on
  the Bluetooth serial protocol.
