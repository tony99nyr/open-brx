# Bench runbook: M5StickS3 bring-up (H7, S57)

The first power-on of our own station firmware (`hardware/m5sticks3/`). Tony handles the hardware and types `1` when a
step is done; the agent runs every command (the [`bench-session` skill](../.claude/skills/bench-session/SKILL.md)).
This is our ESP32 code, so flashing the Stick is fine. **Never flash or modify a BRX gun or headset.**

| gate | what | pass | kit |
|---|---|---|---|
| 0 | toolchain and compile | the sketch compiles for `m5stack_sticks3` | laptop only |
| 1 | flash, boot, serial | `# BRX StickS3 station ready` and a `mode=` line | Stick, USB-C data cable (not charge-only) |
| 2 | IR receive | a grenade beacon decodes as `proto=15 team=2 dmg=8`, genuine | + grenade (or the rig's emitter as control) |
| 3 | BLE advert, kind 5 | the laptop scan (or a HUD) reads the UUID the Stick prints | + laptop BLE or a phone |
| 4 | IR transmit | a HILL flip sends ONE magnitude-50 word that the rig and a stock gun both report | + 1 gun on MCP, the rig's receiver |
| 5 | once per flip | more shots from the owner send nothing; each flip sends exactly one word | as gate 4 |
| 6 | range (optional) | the cliff for `TXPIN 46`, then the Grove emitter | + a gun as witness, 2 ft steps |

## Conventions

- **WSL cannot see USB.** Every flash and serial command runs Windows programs from WSL: the Arduino IDE's bundled
  `arduino-cli.exe`, and Windows Python (`/mnt/c/Users/<you>/.brx-mcp/venv/Scripts/python.exe`, which has pyserial).
  Arguments go on the command line; environment variables do not cross from WSL to Windows.
- **The Windows arduino-cli cannot build from a `\\wsl.localhost` path.** The sketch is staged in
  `%USERPROFILE%\brx-sticks3\m5sticks3\` (the folder name must match the `.ino`), copied from the checkout before each
  compile.
- **COM numbers move.** COM7 and COM8 are the IR rig (CH343 serials `5C93045958` receiver, `5C4C136487` emitter). The
  Stick is the ESP32-S3's own USB, vendor id `0x303a`; find it by that, not by number.
- **The M5Stack board URL is passed per command** (`--additional-urls`), so Tony's Arduino config is not rewritten.

## Gate 0: toolchain and compile (agent, before Tony starts)

The M5Stack core and M5Unified install once; then stage and compile:

```
CLI="/mnt/c/Users/<you>/AppData/Local/Programs/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe"
URL=https://static-cdn.m5stack.com/resource/arduino/package_m5stack_index.json
"$CLI" core install m5stack:esp32 --additional-urls $URL && "$CLI" lib install M5Unified
mkdir -p /mnt/c/Users/<you>/brx-sticks3/m5sticks3 && cp hardware/m5sticks3/*.ino hardware/m5sticks3/*.h /mnt/c/Users/<you>/brx-sticks3/m5sticks3/
cd /mnt/c && "$CLI" compile --fqbn "m5stack:esp32:m5stack_sticks3:PartitionScheme=default_8MB,CDCOnBoot=cdc" --additional-urls $URL 'C:\Users\<you>\brx-sticks3\m5sticks3'
```

**Pass:** the compile ends with a sketch size under the 3 MB app partition. **Log:** core and library versions.

## Gate 1: flash, boot, serial

**Restart: single-click the small side button** (docs.m5stack.com/en/core/StickS3).

1. Tony plugs the Stick into the laptop by USB-C and powers it on. The agent lists ports and picks the `0x303a` one.
2. The agent flashes: `"$CLI" upload --fqbn <as gate 0> -p COM<n> 'C:\Users\<you>\brx-sticks3\m5sticks3'`. The
   factory firmware ignores a software reset, so the first flash needs download mode: Tony holds the Stick's
   SMALL side button (this is also the power button) while plugging in USB, then replugs without the button.
   Later flashes worked without it. The Stick's USB-C cable must carry data: a charge-only cable makes it
   vanish from the port list while its screen stays on.
3. The agent opens the port for 5 s and sends `STATUS`.

**Pass:** `# BRX StickS3 station ready (RX G42 via RMT, speaker off).`, a `# mode=` line, a `STATUS` reply, and the
screen painted. **Log:** the COM port, the mode, id and game from `STATUS`, and the live UUID.

## Gate 2: IR receive (the grenade beacon)

The IR circuit runs off the M5PM1 EXT_5V rail, which M5Unified leaves off by default: the firmware must call
`M5.Power.setExtOutput(true, m5::ext_none)` or the receiver hears nothing.

Control first: the rig's emitter (COM8) sends one known beacon word, `proto 15, team 2, magnitude 8`, at the Stick's
receiver from 1 ft. Then the real thing.

1. `MODE BRIDGE` (the agent). `r` turns the RAW dump off for the capture (it splits frames on the rig).
2. **Control:** the emitter sends the beacon word 3 times. Pass: 3 `SHOT ... proto=15 team=2 dmg=8 parityOK=1
   genuine=1` lines.
3. Tony powers a grenade in Hill mode and holds the Stick's receiver in its beacon cone at 6 ft for 20 s.
   Pass: at least 3 of the ~4 beacons decode as in step 2, and the screen reads NEUTRAL / beacon ok.
4. Tony shoots the grenade with a gun on team 0 (red). Pass: `dmg=50` within ~50 ms, then `OWNER team=0` and an
   `ADVERT` line, and the screen turns red.

**Log:** decode counts per step, any `genuine=0`, and whether the durations look shifted (the receiver polarity is an
assumption; see the README's "Unverified").

## Gate 3: the BLE advert, kind 5

1. The agent reads the Stick's live UUID from `STATUS`.
2. The agent scans from the laptop (Windows Python, `bleak`) for 10 s and lists the service UUIDs it hears.
3. If a HUD phone is at hand: a game or try-out with `station_source: grenade` or none, and the control point shows the
   Stick's owner.

**Pass:** the scanned UUID equals the Stick's printed one, byte for byte (the README's byte-order question), and
decodes to role 1, kind 5, the id and game from `STATUS`, and the owner from gate 2. **Log:** both strings.

## Gate 4: IR transmit (the capture word)

Arm one gun on the MCP session with the silent row (`$SIR,15,0,,28,0,0,1,,*`) and friendly fire off, as Block 7's
arm step does; the rig's receiver (COM7, `native_capture.py`) faces the Stick's IR LED.

1. `MODE HILL`, `RESET`, `TXPIN 46`. The Stick starts its 5 s magnitude-8 beacon.
2. **Control:** the rig receiver reports the beacon: one `proto=15 dmg=8` word about every 5 s.
3. Tony fires the gun once at the Stick's receiver (the gun's own team, say team 1).
   Pass: the Stick prints `proto=0` and `OWNER team=1`, and within 100 ms the rig reports ONE `proto=15 team=1 dmg=50`
   word. The gun on MCP reports `$HIR,<sensor>,15,0,1,50,...` if its headset faces the Stick.

**Log:** the rig's count of magnitude-50 words for the flip, the gun's `$HIR`, and the time from `OWNER` to the word.
A team-1 gun may not report a team-1 word with friendly fire off (F312): note it, and repeat with the gun on team 2.

## Gate 5: once per flip (S57's rule)

1. Tony fires 5 more single shots from the same team-1 gun. Pass: no new `OWNER` line and no magnitude-50 word; the
   5 s beacons continue.
2. A second gun on another team (or the rig's emitter sending a team-3 shot word) takes the hill. Pass: exactly one
   new `OWNER` line and exactly one magnitude-50 word, carrying the new team.

**Log:** words per flip (must be 1), words per non-flip shot (must be 0).

## Gate 6: range (optional)

The README's step 6: `TXPIN 46`, then `TXPIN 10` (the Grove emitter; `TXPIN 9` if it is silent), stepping 2 ft at a
time with a gun as witness. The bare-LED rig cliffed at 8 to 10 ft.

## Restore and close

Re-arm the gun stock (`armgen.py <team> <id> ar volume=65`) and power-cycle it and its headset. Leave the Stick in
`MODE BRIDGE`. Record every gate in the experiment log, and update H7, H8 and F312 from what the gates showed.

## Results (2026-09-23)

- **Gate 0 PASS.** The Arduino IDE's bundled arduino-cli built the sketch with the M5Stack core 3.3.9 and
  M5Unified 0.2.21 (M5GFX 0.2.28), staged in `%USERPROFILE%\brx-sticks3\m5sticks3`. Sketch size 835 KB of the
  3.3 MB app partition.
- **Gate 1 PASS.** The Stick enumerated as vendor `0x303a` (factory firmware pid `0x832b`, COM9; after our
  flash pid `0x1001`, COM10). `STATUS` replied and the screen read "BRIDGE 1 NEUTRAL no beacon yet".
- **Gate 2 FAIL (IR receive).** The rig's own emitter word decoded on the rig's own receiver at 1 ft, but the
  Stick decoded nothing at 2 ft. One burst at 6 in with the room lights off carried correct bit timing (marks
  about 1020/520 us, spaces 480 us) but a short sync (627/895 us) fused it to noise, so no decode; at 3 in the
  widths were garbled. Gun shots at 3 and 6 ft, at the top end and the front face, never decoded. A noise
  stream of about 4 bursts a second of 144 us pulses on a roughly 1.53 ms grid came and went (a thumb over the
  window stopped it); A/B/A tests on the Grove IR emitter and on the rig emitter's aim were inconclusive.
- **Gate 3 PASS (BLE advert).** A laptop `bleak` scan heard the Stick's printed UUID byte for byte at -42 dBm,
  and `brx_mcp.beacon.decode` gave role station, id 1, kind control, team 255 (neutral), state 0, value 0, seq
  1, game 0. The "BLE UUID byte order" item below is now CONFIRMED.
- **Gate 4 HALF PASS (IR transmit).** After the EXT_5V fix, the rig decoded the Stick's HILL beacon twice,
  clean and genuine. But every transmit is followed by `rmt: rmt_receive(401): channel not in enable state`:
  the receiver does not re-arm after a transmit, so HILL mode goes deaf after its first beacon (F314). The
  gun-decode half of gate 4 was NOT RUN.
- **Gates 5 and 6 NOT RUN.** Tony stopped the session to let the receiver be fixed at the desk.

Sheet corrections from this session are folded into gates 1 and 2 above: the download-mode step needs the
Stick's small side button, held only for the first flash after factory firmware; the Stick's cable must carry
data; and the IR receiver needs `M5.Power.setExtOutput(true, m5::ext_none)`, which our firmware lacked until
this session's fix.

## Rerun: gates 2, 4 and 5 (next session, F314)

What the desk established (2026-09-23): the Stick's receiver DOES deliver gun words at 1 ft, as bursts of the right
length, but its output is distorted. The 2 ms sync arrives split (for example 118 + 463 + 908 us), a 0 mark comes out as
150-490 us and a 1 mark as 700-990 us, so the strict decoder rejects every word. A tolerant re-read is **unsafe**: on
real bursts it produced wrong words that passed both parity checks, so it is not in the firmware. RMT only records
edges, so no RMT setting explains stretched marks. Ranked causes to separate at the bench:

1. **Overdrive at close range.** M5's StickS3 page: sender and receiver at least 30 cm apart, closer "can cause bad
   reception"; a gun is far brighter than M5's own LED. The only clean-length bursts came at 1 ft.
2. **Aim.** At 3-6 ft hand-held shots missed even the rig's receiver (0 bursts); at 1 ft the rig decoded 2 of 3.
3. **Ambient disturbance.** A ~650 Hz stream of 144 us pulses came and went (source unproven); it lowers a receiver's
   gain and fuses with words inside the 20 ms idle window.
4. Buffer (96 symbols on the first bring-up, 128 since the desk session) and the 20 ms idle threshold: they cut or fuse long bursts, but a single word fits.
5. Polarity: ruled out (the rig's own word arrived with correct bit order at 6 in).

**Setup.** Rest the gun on something fixed (a box or a tripod), barrel level with the target and pointed straight at
it. Mark 1, 2, 4 and 6 ft on the floor. Put the rig receiver and the Stick's top-end window at the same height, one at
a time, on the same spot.

**Diagnostics first.** Run `stick.py cmd <secs> SELFTEST` first on the Stick alone (no gun, no grenade): it loops the
Stick's own LED into its own receiver and prints PASS or FAIL. It runs at millimetre range, and M5 asks for 30 cm
between sender and receiver, so a FAIL here may be overdrive, not proof the receiver is dead; note it and move on to
the gun tests either way. Then RAW: `stick.py raw <secs>` turns RAW on, captures, and summarises with
`hardware/m5sticks3/tools/rawscan.py` in one step; the rig side still uses `mcp/tools/native_capture.py` (it turns RAW
off itself).

1. **Control, per distance.** 3 shots at the rig receiver. Pass: at least 2 whole words, and note the word.
2. **The Stick, same distance, same mount.** 3 shots. Log the Stick's `SHOT` lines (strict decode) and rawscan's
   CANDIDATE per burst against the rig's word. Walk 1, 2, 4, 6 ft.
   **Gate 2 passes** when the strict decoder reads at least 2 of 3 at some distance of 2 ft or more.
3. **Gate 4 without receive.** `stick.py cmd <secs> "TX 1111000000010011001000010"` sends the capture word
   (from `irbridge.encode_word(proto=15, team=1, damage=50)`); a gun armed on MCP with `$SIR,15,0,,28,0,0,1,,*`
   reports it as `$HIR,<sensor>,15,0,1,50,...`. This half needs no receive fix.
4. **Gates 4 and 5 in full** (after gate 2 passes): HILL mode, a decoded shot flips it, the rig sees ONE magnitude-50
   word per flip, none for a non-flip shot.
5. **Fallback: swap the receiver.** If no distance decodes cleanly, wire a Seeed Grove IR receiver (Vishay TSOP382
   family, per the research cited in `hardware/m5sticks3/README.md`'s "Known pitfalls") to G9 or G10, and repeat step 2
   against it instead of the onboard receiver. The firmware today only reads G42 for receive, so this test needs a
   small firmware change first to read a Grove pin instead, and **that change is not built**. Write it before the
   swap session, not during it.

## Results (2026-09-24, Stick only, firmware `1edaa585`)

No gun, no BLE use, USB on COM10, plus a temporary serial log of button DOWN/HOLD/UP edges with the hold threshold.

- **SELFTEST: still FAIL, same F314 distortion.** 25 bits sent (`1111000000100000100000010`), 23 decoded
  (`00100000010000100000010`); the first mark read 2069 us, then distorted. Consistent with F314; not a new gate.
- **A click opens DIAGNOSTICS, 20 s idle returns home. CONFIRMED.**
- **`setHoldThresh` fix (round 1, `d4839129`). CONFIRMED.** Serial: B's DOWN at 702.432 s, HOLD at 704.432 s,
  exactly 2.000 s against `thresh=2000`; A's threshold read 1000. The earlier "B fires at 1 s" reading is now
  explained as confounded, not refuted: Tony's "1 s" presses ran about 3.5 s, and a 30 s no-touch control logged
  nothing, so that run proved nothing either way. **INCONCLUSIVE**, superseded by this clean reading.
- **A+B joint-hold suppression. CONFIRMED.** Releasing at 2.5 s and 4.5 s fired the single-button holds inside the
  library but produced no RESET and no MODE change.
- **A+B force restart at 10 s. CONFIRMED.** Countdown shown, log `FORCE RESTART (A + B held 7 s)`, ready again
  1.25 s later, boot count rose. New finding: buttons still held at boot logged a "BTN A hold" on the fresh boot
  (harmless; being fixed).
- **Side button (small power button, green LED), on USB power. CONFIRMED.** Single click restarts (screen off
  then on); double click powers off even on USB; a further single click powers it back on. Boot count rose 4 -> 9
  across these presses. F332's lock must block both gestures; F332 stays open (the PM1 write is unconfirmed).
- **Gap, standalone bench mode: HILL and BRIDGE show the same home screen.** Serial logged `MODE HILL`; the
  screen did not change. Filed against F333.
- **Decision:** persist the last `station_config` in NVS so a restart comes back as the same station; the
  operator lock (`lock_s`) stays RAM-only by design. Built and pushed as `69de19ae`.
- **Buttons held through a force restart are ignored at boot (`69de19ae`). CONFIRMED.** A+B held about 12 s:
  `FORCE RESTART` at 7 s, ready 1.25 s later, then no BTN edge, no second restart and no RESET while Tony kept
  holding. The restore itself is untested: it needs Wi-Fi and a config from MC.
- **Bench-mode hint fixed and CONFIRMED.** The hint bar showed the operator's "HOLD B: RESET" in bench mode,
  where B flips HILL/BRIDGE. It now reads "<MODE>   A: DIAG   HOLD B: MODE"; a B hold changed it to BRIDGE on
  screen. This closes the HILL/BRIDGE look-alike gap filed against F333.
- **Bench BRIDGE home fixed and CONFIRMED.** BRIDGE showed the HILL "NEUTRAL, SHOOT TO CAPTURE" screen, which is
  untrue: a BRIDGE only repeats a grenade. With no beacon it now shows "BRIDGE / NO BEACON / MOVE NEAR A GRENADE"
  (Tony read it in full on the Stick); a live beacon shows the owner under a BRIDGE heading (host-tested only).

## Results (2026-09-24 afternoon): transmit range, the USB-host TX bug, and the backlight noise fix

Stick on COM10, rig receiver on COM7, rig emitter on COM8 (the older `ir_emit.ino`, misreads `--gap`). No gun on
BLE; Tony fired a gun by hand. Full evidence: `experiment-log/2026-09.md`, 2026-09-24 afternoon entry.

- **Transmit range CONFIRMED at 5 cm, 30 cm, 1 m and 3 m.** The HILL beacon decoded on the rig receiver at every
  distance; at 3 m on battery with no USB host, 3 of 4 beacons decoded clean and 1 was two bits short.
- **Bug found and fixed (`c98a90d0`): a standalone beacon needs a live USB host.** The Stick stopped beaconing
  once the flashing PC closed its serial port, an HWCDC TX-timeout stall in `loop()`. Fixed with
  `Serial.setTxTimeoutMs(0)`; A/B/A/B on the bench confirmed both the bug and the fix. Filed and closed as
  **F335**; every field station was affected.
- **Safety lesson: never fire a shot word near a gun on this bench.** A `TXN` test hit Tony's gun and did damage.
  Use the silent proto-15 hill word for bench transmit tests instead.
- **Receive still fails at every distance and every source tried** (gun, rig emitter, fresh-boot BRIDGE control).
  The Stick's own receiver loops back its own transmitter at millimetre range and re-arms correctly, so the
  conclusion is the receiver hardware itself, not firmware or the gun's carrier. F314 stays open. Next: the
  second Stick with the emitter at 5 cm, then an external 38 kHz receiver.
- **Noise source found and fixed: the idle-dim backlight PWM (`ed022537`), not ambient IR.** This closes F314's
  ranked cause 3 without closing F314 itself; the missing decode remains unexplained.
- **Two retractions:** the `PINSCAN` floating-pin reading (invalid, this receiver is RMT-only) and the claimed
  front-of-word decoder bug (`fold_glitches` already handles it).

## Results (2026-09-24, late afternoon): the onboard receiver is the limit; an external VS1838B on Grove G9 works

Stick on COM10, rig receiver (VS1838B) on COM7, rig emitter on COM8. Full evidence:
`experiment-log/2026-09.md`, the 2026-09-24 late-afternoon entry.

- **Optical control PASSES: a Sony TV remote decodes on the onboard receiver (G42) at 1 m** (5 frames, each with
  the expected 2.29-2.46 ms header). Same spot, same 30 cm distance, A/B: the remote gave 2 headers from 3
  presses; the rig's 38 kHz emitter gave 0 syncs from 3 words. **Conclusion: the onboard receiver's optics and
  RMT path work; it does not pick up BRX-style IR, gun or emitter.** M5's own IR example matches our setup, an
  April-2026 M5 forum post reports the same "sends but can't receive" symptom, and M5 warns reception is
  abnormal under 30 cm.
- **External receiver PROVEN: a VS1838B on Grove G9 decodes gun shots.** Sharing the rig's VS1838B (3.3 V) on
  the Stick's Grove G9 with a common ground first went dead whenever the Stick's pin was live (A/B/A with the
  remote: rig heard 0, 8, then 0 bursts). Cause: the Stick's pin state dragged the VS1838B's weak pull-up low.
  Fix: an internal pull-up on the Grove receive pin. With the fix, both boards decoded the remote cleanly, and
  the Stick decoded 3 of 3 real gun shots at 1 m as whole 25-bit words (player 4, team 1, magazine 22, parity
  OK), cleaner than the rig, which stitched the same shots from fragments.
- **Firmware (`3baec0ea`):** `RXPIN 42|9|10`, persisted, refuses the TX pin; internal pull-up on a Grove RX pin;
  the `STATUS` RX line names the active pin.
- **F314: root cause found, workaround proven, row stays open.** Not yet built: a standalone wiring (VS1838B
  powered from G10, not the shared rig) and a HILL capture test with real shots on a standalone Stick.


## Bench checks for F389-F398 (moved from `hardware/m5sticks3/README.md`, 2026-09-27)

1. **F389:** Connect by typed MC URL. Send `LINK MUSTER`, push a new lobby game, then confirm STATUS shows the drop and MC shows no socket. Repeat with `LINK OFF`; confirm neither typed nor mDNS reconnects until `LINK RECONNECT`.
2. **F390:** On a MUSTER hill with `ends_in_ms`, confirm it rejoins after the deadline. With an untimed match, confirm lock expiry leaves it offline. Check B three-click rejoin while unlocked, then confirm the same gesture is refused while locked.
3. **F391:** Lock a Stick, power-cycle it, and confirm `STATUS lock_s` remains nonzero and the PMIC side button stays locked. Hold A+B for 7 s and confirm the next boot is unlocked. Then send MC `lock_s: 0` and confirm the lock clears.
4. **F392:** Reproduce `LINK OFF`, `LINK HELD`, `LINK RECONNECT` while Wi-Fi is joining. Compare each PMIC write log and reason with PMIC readback; click the side button once and confirm restart. Record whether a join delays PMIC sync or changes either register.
5. **F397:** Type an MC URL, restart the Stick, and confirm it dials the saved URL without serial input. Send `WIFI CLEAR`, restart, and confirm both Wi-Fi credentials and the typed URL are gone.
6. **F398:** Record `git rev-parse HEAD`, then `stick.py flash` from it. The sha must contain `50515cbc` (the ring fix): the firmware prints no build id, so no earlier sighting proves which layout was on the panel. Arm a pickup and wait for the `NEXT SPAWN` countdown. Photograph the panel square on, next to the simulator's `pickup_countdown.png`. Pass: the ring sits clear of `NEXT SPAWN` and `TAKEN BY`, with the same empty band as the PNG (about 9 rows below the ring). If the panel differs from the PNG, keep the photo: it is the first evidence that the simulator and the panel disagree.

## Stick infrared receive: the grenade, the angle and shoot-to-claim (planned 2026-12-31, post-MVP, F314 and F338)

Plan only: nothing here is built or bought for it. Kit: two Sticks from main on USB, one U002 for each (step 2 can
run with one), one grenade, one gun with its headset, and the rig. About 60 min.

**Set the Stick up like this, for every step.**

- Bench mode: no control job from MC. A Stick that MC armed as a control point still decodes and prints each `SHOT`,
  but it does not let infrared change the owner (`bleHillActive()` in `m5sticks3.ino`). Release it in MC, then
  `WIFI CLEAR`, before a step that reads `OWNER`.
- U002: `TXPIN 46` first, then `RXPIN 10`. Built-in receiver: `RXPIN 42`. `STATUS` names the active pin.
- Leave the light strip off (`STRIPPIN OFF`, unplugged) for steps 1 and 2. Strip data on G9 with receive on G10 is
  allowed by the firmware, but the two have not run together. The U002 cannot send then: its transmit pin is G9 too.
  To run both, the strip takes the Grove port and the U002 takes G10, 5 V and GND on the HAT header, with its
  transmit wire not connected.
- `stick.py cmd <secs> <commands>` in one session. On a MacBook, opening the port restarts the Stick.

**Already answered, do not run again** (log 2026-10-24): the U002 decodes a gun at 3 to 30 m (10/10 pulls at each
mark) and at 67 m (11/11). Face up on the ground it fails from 2 m. The built-in receiver decodes no BRX word at any
distance tried (F314).

1. **Read a real grenade, near and touching (15 min).** `MODE BRIDGE`, grenade in Hill mode, neutral. Receiver
   against the grenade's window (0 cm), then at 5, 10, 30 and 100 cm, 60 s at each: about 12 beacons are due. U002
   first, then the built-in receiver at the same marks. A receiver can overload when the sender is very close, so a
   fail at 0 cm with a pass at 10 cm or more is a result: it sets the gap in a mount.
   Pass at a mark: 10 of 12 `SHOT` lines with `proto=15 team=2 dmg=8 genuine=1`. Then shoot the grenade once with a
   red gun at the best mark: `dmg=50`, then `OWNER team=0`. Control: cloth between them gives 0.
2. **The angle, and two receivers (20 min, outdoors).** The log has two points only: about 35 degrees off the axis
   passed (12/12) and about 50 degrees failed (0/10). Both came from a face-up unit at 1 and 2 m. U002 on its side on
   a box, gun braced at 10 m, 5 pulls at each of 0, 20, 30, 40, 50, 60 and 90 degrees, one side then the other.
   Then two Sticks, each with a U002, at 90 degrees to each other on the box: walk a half circle at 10 m and log which
   Stick hears each pull. A direction that neither hears is a gap. The firmware reads one receive pin, so two receivers
   on one Stick need new code: do not wire that here. Control: cloth over the receiver at 0 degrees gives 0.
3. **Shoot to claim, no grenade (20 min; the open part of F314).** One Stick on its own battery, U002, `MODE HILL`,
   `RESET`. Set it up over USB, then unplug it: read the owner on the screen. Gun 5 m away, then 15 m.
   - One pull from the red gun takes the neutral hill, because any shot takes a neutral one.
   - Move the gun to blue. The hill flips when blue's total damage reaches what red holds. Count `$ALCD` rounds, not
     trigger pulls.
   - More blue shots change nothing. Pass: 5 of 5 takes at each distance, each flip on the expected round.
   - Repeat one take on USB, with the rig receiver beside the Stick. Pass: one `OWNER` line and one magnitude-50 word
     for each flip, and none for a shot that does not flip it. The Stick may hear its own word: it must not count it.
   - Last, connect the strip as above and repeat 5 takes. Fewer decodes than without the strip is a fail for the pair.
   - Control: cloth over the receiver, 5 pulls, no change of owner.

**Log:** counts for each mark, the receiver used, and any `genuine=0`. A pass in step 3 closes F314.
