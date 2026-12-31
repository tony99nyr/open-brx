# Grenade IR bench (run sheet)

**Updated: 2026-12-31** (rungs **T**, **N** and **P** added; nothing new has run). One gun, one grenade, the rig. Tool: `mcp/tools/grenade_bench.py` (every phase is
announced with its length; nothing waits on you, so read the phase text before it starts), plus
`native_capture.py` and `ir-emit` one-liners.

**Read this sheet in three parts, in this order:** *What is answered* (so nobody re-runs it), the **rung
index** (what is left), then *Setup*. Everything that ran and answered is out of this file entirely, in
[`archive/bench-grenade-answered.md`](archive/bench-grenade-answered.md), so nothing on the path from the
top to the next rung is closed work.

**The WIRE facts this sheet produced live in
[`../protocol/brx-ir-protocol.md`](../protocol/brx-ir-protocol.md) §"The grenade beacon"** — beacon format,
capture pair, `mag=50`/`mag=53` semantics, the fn-28 row, polarity. That is the canonical home and this sheet
does not restate it.

## Run history

Three runs (2026-09-04 morning, 2026-09-10 early, 2026-09-10 evening) produced everything in *What is
answered* below. The run-by-run table, with the log anchor for each, is archived at
[`archive/bench-grenade-answered.md`](archive/bench-grenade-answered.md).

## What is answered — do NOT re-run

⚠ **The findings below are one line each on purpose.** Every wire detail — the beacon format, the capture
pair's timing, `mag=50`/`mag=53` semantics, the fn-28 row and the polarity rule — is written out once, in
[`../protocol/brx-ir-protocol.md`](../protocol/brx-ir-protocol.md) §"The grenade beacon". Read it there. This
table exists to stop a rung being re-run, not to be a second copy that can disagree with the first.

| | finding | still open? |
|---|---|---|
| **Beacon** | `proto=15`, team bits = owner, magnitude = MODE (hill 8 at ~5 s, respawn 6 at ~2.5 s, boot 56). **Neutral = team 2.** Magnitude is a fixed mode id, **not** a charge level | no |
| **Decode census** | across every session, unambiguous proto-15 decodes are **mag=8 ×96** · **mag=6 ×63** · **53 ×4 / 50 ×3** · **56 ×1**, plus two lone stitched decodes (**55** and **2**, probably stitch artefacts; the mag=2 one carries `player=42`, which no other beacon does). ⚠ **Recounted 2026-09-10** — an earlier "84 decodes, three values" line here was both miscounted and wrong about the spread | no |
| **Capture** | shoot it; **ANY weapon**; charge accumulates and **the attacker wins ties** | 🟠 **the CURRENCY is not settled** — rung **X**, **F70**, **F76** |
| **Announcement** | `mag=50` = the new owner, ~50 ms after the shot, on EVERY capture. `mag=53` = the state LEFT, on the NEXT beacon cycle ~5 s later, and **only when the outgoing state was neutral** (n=2). A node fires on `mag=50` alone | no |
| **Reading it in a hosted game** | `$SIR,15,0,,28` — fn 28 registers with ZERO player feedback — plus the `engine.js` parse (F72). Both confirmed on a real beacon over BLE, not only the ESP32 rig | no |
| **Polarity** | fn 28 is enemy-only at `$GSET` t1=0; **t1=1 lifts the gate** and ownership arrives in `$HIR` token 4. **KotH wants FF on** | no |
| **Capture, end to end** | ✅ one AR round flipped a neutral hill, read over BLE, grenade confirmed blue + beeping by eye (2026-09-10 evening) | no |
| **Non-capturing hit** | no **DECODABLE** word — the grenade appears to announce captures, not hits. ⚠ NOT a proven silence: a reply inside the shooter's own burst is invisible to every capture taken so far, and that is exactly where a hit word would sit | 🟡 **F75**, gated on **B0** |

## Still to run

**Rung index.** These letters are this sheet's own, not followup ids. ⚠ Two pairs read alike and are
different rungs: **B0** (geometry) is not **B** (the missing hill words), and **F** (the RF question) is not
**F75** (the non-capturing hit).

| rung | subject | status | cost |
|---|---|---|---|
| **B0** | geometry: the receiver must see the GRENADE, not the shooter | ⬜ **do first** — gates B and F75 | free |
| **X** | settle the capture currency: a high-magnitude word from a non-`t1=2` weapon | ⬜ settles **F70** and **F76** | 15 min, one gun |
| **C** | both instruments on ONE window: is the hill's `proto=0` damage continuous or conditional? | ✅ answered 2026-09-11 with F69 (closed, refuted): there is no `proto=0` word; the gun's own fn 24 row makes the chip damage. Do not run | none |
| **Z1 / Z2 / Z3** | the hosted rate-of-fire boost: the t14 floor, an ammo-preserving push/revert, fire it off a real beacon | ⬜ blocks **F87** | 25 min |
| **D** | the contest with TWO guns, and the shield grant test (fn 11/18 on `<15,0>`) | ⬜ the rate-of-fire half is ANSWERED (a clean null); **shield is untested** | 20 min, two guns |
| **F75** | does a non-capturing hit emit anything? | ⬜ gated on **B0** | native game |
| **M** | max charge: does a hill cap, and how long does a full one take to build? | ⬜ tuning only | — |
| **B** | the missing hill words: a boot word on power-up, a button word on a press | ⬜ | 15 min |
| **E** | the three silent modes: what do Assault / CTF / Frag actually emit? | ⬜ **G9**, **G10** | 20 min, receiver only |
| **F** | does the grenade emit over Bluetooth/RF at all? | ⬜ never run | 2 min |
| **T** | the blast: a Frag grenade in a hosted match, who is hurt and how the death counts | ⬜ before **N** and **P** | 45 min, two guns, two phones, MC |
| **N** | the grenade as a control point in a hosted match: own-team report, range, score, team 2 | ⬜ post-MVP (**F338**) | 60 min, two guns, two phones, MC |
| **P** | the grenade as a respawn station: the native game, then what a hosted gun reports | ⬜ post-MVP (**F338**) | 25 min, two guns |
| **S** | every hosted callout by ear, and fn 28 on a real beacon | ✅ 2026-09-10 evening | — |
| **Y** | can the GUN play the beacon? (`<soundID>` on fn 28) | ✅ no: fn 28 ignores it, so hill audio is node work | — |
| **R** | beacon range | ✅ by estimate: solid at desk range, intermittent by ~30 ft | — |

### In value order

**B0. Geometry: receiver sees the GRENADE, not the SHOOTER (free, do first).**
`mag=50`'s reply is essentially instantaneous (~50 ms), so on the IR rig alone it overlaps the gun's own word
and only ever arrives stitched — a BLE stream sidesteps this by reading the host's decoded interpretation
directly, which is how the capture pair timing got corrected (2026-09-10 evening: `mag=53` turned out to
arrive 5 s later on the next beacon cycle, not in the same burst at all). For anyone repeating this on the IR
rig alone, geometry still matters for `mag=50`: no decoder separates two simultaneous transmitters. Put board A
behind the grenade, or have the shooter fire across the receiver's view. ⚠ **Any word that only occurs inside a
shot's burst has been invisible to every capture ever taken on the rig**, which is exactly where F75's "hit but
not captured" signal would hide. Gates B and F75.

**F75. Does a non-capturing hit emit anything?** In a NATIVE game, stand in an enemy hill and deliberately MISS.
Still says "contested" ⇒ native infers it too and we lose nothing. Silent ⇒ there is a hit word, and B0's
geometry is what will catch it.

**C. Both instruments on ONE window (10 min, board A + a gun on BLE).** ⚠ **Restored 2026-09-10 — the
2026-09-10 rewrite deleted this rung, and it is the named missing control for F69, which is still 🔴 and still
kills players.** Board A beside the headset AND the gun on BLE at the same time, while a NON-OWNER stands in
the hill. Settles whether the `proto=0 mag=8` damage word is continuous or conditional on ownership — the
comparison this session made across two different windows and therefore could not make at all.

**D. The contest, and Tony's shield design (20 min, TWO guns).** ⚠ **Also restored — `HANDOFF.md` and
`docs/archive/utility-roadmap.md` both still depend on this rung.** Both guns armed by us, both carrying a protocol-15 row,
on opposing teams, alternately capturing; watch each gun's view of the same beacon. Then the design test:
`<15,0>` on a **grant** function (fn 11 add shield, or 18) with friendly fire OFF, so ally polarity should
shield the HOLDER while `<0,0>` on fn 1 damages the challenger. ⚠ Arm from `$CLEAR` — an in-place `$SIR` row
replacement is unverified and probably voided the first attempt.
✅ **The rate-of-fire half of this rung's motivating belief is already answered — 2026-09-10 (evening), a clean
null: holding a hill (fn 28) does not change `$ALCD` cadence (102.0 vs 101.6 ms/round, control inside the
measurement — the hill flipped teams mid-burst with no cadence change). Hosted-only; native cannot be
instrumented this way. See `docs/experiment-log/2026-09.md` 2026-09-10 (evening, cont.) and bench-queue BQ-D7.**
**Shield remains untested** for the same reason fn 28 answered nothing here — it grants nothing. Testing it
still needs the grant-function design test above. ⚠ **And the grant-function design test cannot serve a
rate-of-fire boost even if it works**, because an ally grant on `<15,0>` at t1 = 0 makes the gun deaf to
enemy-held hills — one cell cannot both read every owner and grant only to the owner
(`docs/archive/utility-roadmap.md` "Why the firmware cannot grant it"). The hosted, node-side boost is **rung Z**.

**Z. The hosted rate-of-fire boost, end to end (25 min, one gun; step 1 needs no grenade).** Rung D's
motivating belief was "holding the hill makes you shoot faster." The hosted null (above) says the grenade will
not do it, so the mode has to do it from the node: reduce `$WEAP` **t14** while your team owns the point, put it
back when you lose it (design: `docs/archive/utility-roadmap.md` "Rewarding the holder"; implementation **F87**). Three
steps, each answering one thing, and step 1 is the one with value beyond KotH.

**Z1. Sweep t14 and find the floor (10 min, NO grenade, one gun on BLE).** t14 is calibrated at ~1 ms/round but
only at one point (t14 = 100 → 101.6/102.0 ms/round). Arm with `arm_sequence(...)`, AR in slot 0, then re-push
slot 0 with **t14 = 100, then 70, then 50, then 30**, and after each push fire a full magazine with the trigger
HELD. For each value record ms/round from `$ALCD` decrements and the first/last frame timestamps.
Answers: **is t14 linear in ms/round across the range** (does 50 actually give ~50?), and **where is the
floor** — the value at which measured ms/round stops tracking t14, which is either a firmware clamp or the IR
emitter's own repetition limit. That number is what a boost ratio has to stay above, and nothing in the mode can
be balanced without it. ⚠ Also watch `$ALCD` **token 2** (live accuracy) across the sweep if the loadout carries
non-stock t21/t22 — a faster cadence is predicted to bite harder on the recoil model (F46) and this is the
cheapest place anyone will ever see whether it does. With stock t21 = t22 = 100 the model is disabled, so run
the sweep at stock first and only then, if there is time, with a t22 below 100.

**Z2. Does the push/revert loop preserve ammo exactly? (5 min, NO grenade).** The exploit check. With a
partially-spent magazine at a KNOWN count (fire n rounds, read `$ALCD`), push the boosted `$WEAP` followed
immediately by `$AMMO,0,<that mag>,<that reserve>,1,*`, and read `$ALCD` back. Then revert the same way.
Answers: **does the restore land the exact count** (a `$WEAP` re-push resets ammo to the frame's values, so
without the restore this is a free reload every time a player steps onto their own hill), **how visible is the
blip** between the two frames, and **what happens if the pair arrives mid-burst** — repeat once with the trigger
held through the push, and look for a torn or duplicated `$ALCD` count. Also drop and restore the BLE link while
boosted, to confirm the gun keeps the boosted `$WEAP` across a reconnect (§7 says weapon config survives), which
is why the design reverts unconditionally on reconnect.

**Z3. Fire it off a real beacon (10 min, grenade set to HILL).** The loop closed. `arm_sequence(..., extra_sir=
("$SIR,15,0,,28,0,0,1,,*",), ...)` with `$GSET` t1 = 1, gun on the owning team; capture the hill, then let the
node logic (or a hand-driven equivalent) apply the boost on the first `$HIR,...,15,0,<my team>,8,...` and revert
when the point is taken back or the beacon goes stale (≥ 2 missed beacons, ~12 s — rung R). Answers: **does the
transition land at a usable moment**, and **does the boost survive the ~5 s beacon granularity** without
churning at the edge of range.

⚠ **Method traps, all of which have already cost this project bench time:**
- **Count `$ALCD` magazine decrements, never trigger pulls.** Under this gun's fire mode 14 a single `$BUT`
  press sometimes releases TWO rounds (`$ALCD` 25→24 across two frames from one press, 2026-09-10). Every
  ms/round number in Z1 is decrements over elapsed frame time, or it is not a number.
- **`$SPAWN` before every arm.** A gun latches an IR event and replays it every ~5 s with nothing in the air
  (F74) — that phantom is what voided the first U11′ sweep.
- **Use `arm_sequence()` from `mcp/brx_mcp/gameconfig.py`; do not hand-roll frames.** A hand-rolled sequence
  earlier on 2026-09-10 omitted `$AMMO` and `$BMAP` and used `$SPAWN,*` for `$SPAWN,,*`: the gun showed HP and
  armour, looked armed, and the trigger fired nothing, three times. `arm_sequence()` validates itself before it
  returns.
- **Change ONE token.** Re-push the whole slot-0 frame with only t14 different — t15 (850) is the swap delay and
  a compiler that trusts the APK field order writes the rate there and ships every weapon at 10 shots/s.
- **Do not end on a bare `$CLEAR`.** Re-arm, or the gun is left with no `$SIR` table and cannot be hit.

**X. Settle the capture currency (15 min, one gun).** The one trial that discriminates and has never been run.
Every reading so far confounds magnitude with the extra-headset block, because the only high-magnitude word
fired was a shotgun's `t12`. **Fire a HIGH-MAGNITUDE word from a NON-`t1=2` weapon** — boost an AR's `$WEAP`
t5 to ~70 — into a hill seeded with 45. If it takes the point, the currency is magnitude and F76's per-weapon
counts are wrong. If it does NOT, the extra-headset block is doing the work and F76's counts may be right for
ordinary weapons. Either way F70 and F76 both resolve. ⚠ Verify the magnitude on the wire before trusting the
run — `$WEAP` t5 is the raw IR magnitude (`$HIR` tok5), so board A should read ~70.
⚠ **Method note, added 2026-09-10 evening: do not count trigger pulls.** An unrelated observation the same
session — taking a red-held hill cost roughly 4 magazine decrements where taking a neutral one cost 1,
qualitatively consistent with charge accumulation — turned out to be uncountable as a number, because **a
single `$BUT` press sometimes released TWO rounds under this gun's fire mode 14** (`$ALCD` decremented 25→24
across two frames from one press). So "4 rounds" was really "4 magazine decrements, of unverified magnitude
each," not a measurement. Rung X must read `$ALCD` deltas on the wire and verify magnitude on board A, never
trust one-press-one-round.

**M. Max charge.** Does a hill cap, and how long does a full one take to build? Needed only to tune contest
difficulty.

**B. The missing hill words (15 min).** Respawn has boot (`mag=56`, arms guns pre-game) and button (beacon +
crit bit) words. **Only the hill BEACON and its capture pair are captured.** Look for a hill boot word on
power-up and a button word on a press — a boot word would let a Utility Box announce a point.

**E. The three silent modes (20 min, receiver only).** `reference/grenade.md` says Assault (green), CTF (white)
and Frag (red) do not beacon. Verify, and find what they DO emit: a capture word when shot, a blast word when
detonated (**G10**), CTF team assignment (**G9**). If Assault/CTF are truly silent a hosted game cannot read
them, which is worth knowing before anyone designs a mode around them.

**F. Never run.** Q0: does the grenade emit over Bluetooth/RF at all (`grenade_bench.py rf`)?

**T. The blast: a Frag grenade in a hosted match (45 min, two guns, two phones, MC, the rig receiver).** Run it before
**N** and **P**. Never tested in a hosted game. A button press on an unpaired Frag grenade gave no BLE frame
(2026-08, log entry 35), and its infrared word has never been captured. So nobody knows if the word names a thrower.
A gun ignores a word whose `<protocol,subtype>` cell is not in its `$SIR` table, so "nothing happens" is a likely result.

1. **Set up and pair (native, no BLE).** Grenade off, on, wait for green; hold the top button about 4 s to the long
   beep, keep holding, release on **red**; white means locked. Power-cycle it: the boot flash must be red. Then pair
   it: power gun A on with the RIGHT button held ("install accessory") and shoot the grenade at once
   ([`reference/grenade.md`](reference/grenade.md) → *Using it as a thrown grenade*). A's headset must be linked.
2. **Control: the native blast.** Native game on both guns, B on the other team, both 2 m from the grenade. Press the
   button near A and step back. Record who loses health or dies. If nobody does, fix the pairing first: the hosted
   steps would prove nothing.
3. **Capture the word.** Repeat step 2 with the rig receiver on the grenade, all guns out of its view
   (`$PY native_capture.py frag-blast COM7 30`). Repeat with the grenade paired to B. Write down the protocol, player,
   team and magnitude. If the player or team field changes with the pairing, the word can name its thrower.
   Compare the cell with the `$SIR` rows of the match bundle: that predicts step 4.
4. **Hosted match.** TDM from MC, A and B on opposing teams, both live, nobody shot for 10 s. Set the blast off at
   1, 3 and 6 m, one player respawned to full health between blasts. After each: `$HIR`, `$HP` and `$LCD` from each
   gun, the health on each phone, and the MC feed. Test A (the thrower) and B at each distance.
   If the pairing does not survive the arm, or the button does nothing, that is the result: record it and stop.
5. **The death, with no known thrower.** Bring B to low health with a rig emitter word from player 0, wait 10 s, then
   set the blast off. Expect the phone to say that the killer is unknown, and MC to count the death for B and a kill
   for nobody (F80, F81). Then repeat with A shooting B once less than 2 s before the blast. Record if A gets the kill: the
   phone credits a hit of the last 2 s (`DEATH_LATCH_MS`), so this can be wrong.

**Record:** for each blast, the distance, who was hit, the frames, and what the phone and MC showed. No pass line for
steps 4 and 5: they decide what a grenade may be in a hosted game.

**N. The grenade as a control point in a hosted match (60 min, two guns, two phones, MC).** The 2026-09-10 bench
proved the beacon on one gun over BLE. The phone (`app/src/hill.js`) and MC (`mc/scoring.py`) have code that turns it
into a score, but no real match with a grenade is on record. One grenade only: a beacon carries no point id
(**F88**), so do not add a second grenade or a phone hill, and do not try Domination. Run the steps in this order.

1. **Own-team report (F312).** Run [`bench-2026-09-24.md`](bench-2026-09-24.md) Block 7 step 8 and record it there.
   Do it first: MC compiles King of the Hill with friendly fire off. If the guns drop the word of their own team,
   the holders cannot count their own hill, and step 3 scores only what an enemy phone hears.
2. **Range (tape measure, one gun on BLE).** Rung **R** is an estimate. Hill grenade owned by the other team, gun
   still, 2 minutes at each of 3, 6, 9 and 12 m, first with the headset front to the grenade, then with the back.
   Log the beacons heard out of 24 and the longest gap. A gap over 12 s (`GRENADE_STALE_MS`) makes the phone drop
   the hill, so the useful range is the last distance with no such gap.
3. **Hold time and score (one 5 minute match).** Load KOTH, then `PUT /api/config` with `station_source: "grenade"`.
   Two players on the stock teams, red and blue. Power-cycle the grenade first, so it starts neutral. Red takes it and stays within
   3 m for 60 s by a stopwatch, with blue also in range. Blue takes it and holds for 60 s, with red in range.
   Then both walk out of range for 60 s, and return. Compare the stopwatch with both phones' tallies and with the
   MC recap, and write down which phone reported each hold.
   Pass: each team's recap time is within 5 s of the stopwatch for its two attended holds, and the winner is right.
   If step 1 found that a gun drops its own team's word, the phone of the new owner misses its own capture and can
   count for the old owner until the 12 s limit: record that error, do not widen the pass line.
   Record the unattended 60 s apart: nobody hears the hill then, so expect all but the first 12 s to be missing
   (**F92**).
   Control: the same match on a phone hill.
4. **Team 2 as neutral (F82).** MC refuses team 2 in a hill mode, so arm by hand: gun A on team 2, gun B on team 1,
   both with friendly fire off and `$SIR,15,0,,28,0,0,1,,*`. Put both beside a neutral hill for 60 s.
   Prediction: B reports about 12 beacons and A none. Then arm A on team 3 and repeat: A must now report them.

**P. The grenade as a respawn station (25 min, two guns).** The native words are answered
([`reference/grenade.md`](reference/grenade.md) → *Respawn Station mode*), mostly with our emitter in place of the
grenade. The native game is the case that can pass. A hosted game ignores all three station words, and the phone
skips magnitude 6, so step 2 records and has no pass line. Phone and Stick stations are the hosted respawn.

1. **Native, the real grenade.** RESPAWN (yellow), power-cycled, both guns shown the beacon before the start. Start a
   native TDM on both guns, with no BLE. Gun A claims the grenade for its team, then B kills A away from it. A must
   stay dead on a trigger pull. Bring A to the grenade: once with the button, once with the headset front and the
   trigger. Pass: A comes back both times. Control: B, on the other team, is killed and must not come back there.
2. **Hosted, record only.** One gun armed with `arm_sequence()` and the `<15,0>` fn-28 row, friendly fire on, on BLE.
   Log every `$HIR` and `$HP` for 30 s beside the grenade alive, then 30 s dead, then with one button press in each
   state. Finish with a host `$SPAWN` and re-arm. Expect beacons at magnitude 6 while alive, no revive, and probably
   nothing while dead (a dead gun does not register a fn-28 word, [`ir-callouts.md`](ir-callouts.md)).

## Answered rungs, and the answered appendix steps

Rungs S, Y, R and appendix steps 2, 3 and 4 are done. The rig commands, controls and traps they used are
copied below in *Setup*, so this sheet does not depend on the archive to run anything. The findings, the
run history and the by-ear detail are archived whole at
[`archive/bench-grenade-answered.md`](archive/bench-grenade-answered.md) — run history, plus the
original command appendix. Do not re-run them.

## Setup (5 min)

1. **Power-cycle the gun AND its headset** (screamer rule). Use `Tactix-9498` (`DF:F5:DA:08:94:98`), last
   bench's victim. If it will not connect, `python.exe -m brx_mcp scan` and pick another.
2. **Rig:** receiver board on **COM7**, emitter on **COM8** (both enumerated 2026-09-04). Emitter LED
   pointed at a headset dome from **no more than 3 ft** (it reaches 6/6 at 3 ft, ceiling 8-9 ft).
   Receiver next to the headset, facing where the grenade will be.
3. **Grenade** charged and set to **RESPAWN (yellow)** before you start:
   off, on, wait for green; hold the top button about 4 s until the long beep; keep holding while it
   cycles colours; release on **yellow**; LED goes **white** = locked. Power-cycle it: the boot flash
   should be yellow for about 1 s. Leave it **neutral** (do not shoot it yet).
4. A **cardboard box with a lid** within reach.
5. A shell in WSL:

```bash
PY=/mnt/c/Users/<you>/.brx-mcp/venv/Scripts/python.exe
cd ~/gitrepos/battlecompany/mcp/tools
GUN=DF:F5:DA:08:94:98
```

**The rig commands, controls and traps from the answered steps** (kept here so this sheet never
depends on the archive to run the rig; the findings they produced are in
[`archive/bench-grenade-answered.md`](archive/bench-grenade-answered.md)):

- **Bare watch + box test.** Grenade emitter side facing the headset front, 1 ft. Hands off. At the
  **BOX IT NOW** call, put the grenade in the closed box.

  ```bash
  $PY grenade_bench.py watch $GUN 40 bare COM7
  ```

  Expect a beacon every ~2.5 s shown as `GRENADE RESPAWN owner=team2`, the witness reporting 52 edges
  per beacon, both stopping in the box. At the end it prints the **replay word** for each distinct
  beacon. Write the word down if it differs from the predicted `1111000000100000011000001` (owner
  team2) or `1111000000010000011000001` (owner team1). ⚠ **Trap:** if the witness reports more than 54 edges per
  beacon the grenade uses a longer word than a shot, and any replay must use the raw word from this
  log, not the gun echo.

- **Passthrough watch, gun spawned in a game.** Same placement. At about 10 s, shoot the grenade once
  with this gun (it should chime and turn blue). No box this time.

  ```bash
  $PY grenade_bench.py watch $GUN 30 passthru
  ```

  Expect beacons still visible while spawned, flipping from `owner=team2` to `owner=team1/blue` after
  the shot. If none appear, run the control to confirm the row is the variable, then move on:

  ```bash
  $PY grenade_bench.py watch $GUN 20 game
  ```

- **Respawn station (5 min, the big one).** Power-cycle the grenade first so it is neutral again.
  Emitter at a dome, ≤ 3 ft.

  ```bash
  $PY grenade_bench.py respawn $GUN COM8 passthru COM7
  ```

  Phases, each announced on screen with its length: (1) **CLAIM + ARM (30 s)** — shoot the grenade
  once, hold it facing the headset front, press its button once at the 15 s call; (2) **KILL** — the
  emitter shoots the gun dead, move it closer and re-run if it prints NOT killed; (3) **GRENADE BUTTON
  (15 s)** — press the button next to the dead headset, twice on the calls; (4) **HEADSET-FRONT +
  TRIGGER (15 s)**, only if still dead — face the grenade with the headset front, pull the trigger
  twice; (5) **REPLAY (about 25 s)**, only if still dead — box the real grenade, the emitter sends the
  beacon words; (6) **HOST `$SPAWN`** — kills the gun again if something revived it, then sends the
  host respawn; (7) **AFTERMATH (10 s)** — hands off. It ends with a verdict table. ⚠ **Trap: a
  receive-only arm cannot shoot.** Include a `$WEAP` row with ammo whenever this rung is repeated (the
  first pass of the capture rung failed for exactly this reason).

## Appendix — the original step-by-step programme (written 2026-09-04)

**Steps 1 (Respawn captures), 2, 3 and 4 are ANSWERED** — see *What is answered* above, and
[`archive/bench-grenade-answered.md`](archive/bench-grenade-answered.md) for their exact commands, controls
and traps. What survives here is what is still to run: steps 0, the rest of 1, 5 and 6. Stamps per step.

### A. Still outstanding

#### 0. RF check (2 min, no gun) — ⬜ **OUTSTANDING** = rung **F**

```bash
$PY grenade_bench.py rf
```

Two BLE scans, grenade off then on, and it prints the difference. Follow the two prompts.
**Expect:** nothing new. Anything new is a finding: re-run once to make sure it is not a late gun.

#### 1. Listen with the receiver only (5 min, no gun, no BLE) — ✅ Respawn + Hill done; ⬜ the **Assault / CTF / Frag** captures are rung **E**

The receiver alone, pointed at the grenade from about 1 ft. One capture per mode so the file name
says what it holds. Each writes `~/.brx-mcp/ir-captures/<time>-<label>.log` and prints every decoded
word as `WORD ... proto= player= team= mag= crit= sub= parity=`; a word longer than 25 bits is printed
raw, which is a finding, not an error.

```bash
$PY native_capture.py respawn-neutral COM7 30     # RESPAWN, untouched: the passive beacon
$PY native_capture.py respawn-button  COM7 30     # RESPAWN: press the button once at ~5 s, again at ~15 s
$PY native_capture.py hill-neutral    COM7 30     # set HILL (blue), untouched
$PY native_capture.py hill-button     COM7 30     # HILL: press the button at ~5 s and ~15 s
```

Then, only if a second gun is handy to shoot with (any native game on it, no BLE), one capture each
where you **shoot the grenade at ~10 s**, receiver still on the grenade, gun off to the side so its
own shot is not what the receiver sees:

```bash
$PY native_capture.py assault-shot COM7 30        # set ASSAULT (green)
$PY native_capture.py ctf-shot     COM7 30        # set CTF (white)
$PY native_capture.py frag-button  COM7 30        # set FRAG (red), press the button at ~10 s
```

**Expect:** Respawn beacons as `proto=15 team=2 mag=6` about every 2.5 s, Hill as `mag=8` about every
5 s, 52 edges each. Anything else is new: a button-press word, a longer frame, a claim acknowledgement
from Assault or CTF. If a mode shows **nothing at all** on the receiver but the gun reacts to it in
step 2, that is the RF question answered the other way, so say so.

Reset the grenade to **RESPAWN (yellow)** and power-cycle it before any of part B's steps.

#### 5. Hill impersonation (3 min) — ⬜ **OUTSTANDING**, and largely superseded: the REAL hill is now proven end to end, so what is left here is the emitter REPLAY halves (phases 3 and 4)

Set the grenade to **HILL (blue)**: same setup procedure, release on blue, power-cycle, confirm the
blue boot flash. Grenade neutral, emitter at a dome.

```bash
$PY grenade_bench.py hill $GUN COM8 game
```

1. **REAL HILL (25 s):** shoot the grenade once, hold it facing the headset. Chime? "control point
   captured"? ticking? Fire 3 shots on the call: faster than normal?
2. **SILENCE (10 s):** box the grenade, fire 3 shots at the normal rate.
3. **REPLAY (25 s):** our emitter sends the Hill word every 4 s. Same reaction as phase 1?
4. **ENEMY HILL (12 s):** the Hill word owned by team 2. Different sound?

**If phase 1 got no reaction at all**, our game config does not react to a hill, and the replay says
nothing. Repeat in a **native** game: start a manual game on the gun, no BLE, and run

```bash
$PY -m brx_mcp ir-emit 1111000000010000100000010 COM8 6
```

#### 6. Optional: Assault and CTF on the gun stream (3 min) — ⬜ **OUTSTANDING** = part of rung **E**

Grenade in **ASSAULT (green)**, then again in **CTF (white)**:

```bash
$PY grenade_bench.py watch $GUN 30 bare COM7
```

Shoot the grenade at about 10 s with a second gun, or re-run in `passthru` and shoot it with this one.
**Expect:** nothing on the gun stream (they do not beacon). Skip this if step 1's Assault and CTF
captures already showed what they emit on a shot.

## Afterwards

Paste the terminal output and your notes here in chat. Session close is the usual three writes
(`CLAUDE.md`): one entry in [`experiment-log/2026-09.md`](experiment-log/2026-09.md), one
[`FOLLOWUPS.md`](FOLLOWUPS.md) diff, one [`HANDOFF.md`](HANDOFF.md) replacement — plus the FACT into
[`../protocol/brx-ir-protocol.md`](../protocol/brx-ir-protocol.md) or
[`reference/grenade.md`](reference/grenade.md) in the same commit, and this sheet's rung index restamped.

## Replay words

The `ir-emit` one-liners (respawn beacons per owner team, hill beacons, the kill shot) and the
protocol-15 passthrough rows moved to `docs/reference/grenade.md` → *Replay words* on 2026-09-06.
