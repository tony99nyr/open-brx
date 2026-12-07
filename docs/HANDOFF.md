# Handoff: Open BRX
**State as of 2026-10-27.** This is the current truth; history is `git log -p -- docs/HANDOFF.md`.
Open MVP work is [`FOLLOWUPS.md`](FOLLOWUPS.md) (desk, bench, decision); ideas and the roadmap are [`post-mvp.md`](post-mvp.md);
what is done is [`archive/followups-closed.md`](archive/followups-closed.md). The bench order is [`bench-plan.md`](bench-plan.md).
What 1.0.0 ships is [`release-1.0.md`](release-1.0.md); the roadmap after it is [`post-launch.md`](post-launch.md).
Update only the lane you worked.
## State of main (2026-10-27)
**App 0.4.29 is the last published build** (`app-v0.4.29`, 2026-10-25). Publishing waits for Tony's own go. The next
bench is the Sunday AM sheet at the top of [`bench-plan.md`](bench-plan.md) (2026-11-01), then NEXT, "the bench after 0.4.30": every MVP BENCH row in rig order;
each step cites the sheet that holds its procedure. Reflash every Stick from main before a Stick step. The iPhone X
build (B21 iOS half) is Tony's MacBook step, `.claude/skills/iphone-build`. The 2026-10-17 field report
([`field-2026-10-17.md`](field-2026-10-17.md)) is closed at the desk; its evidence bundle is unscrubbed and stays off
the repo and off public issues. Tony's balance calls are in [`balance-decisions.md`](balance-decisions.md).
Every firmware fact from the drive is a disassembly reading until a bench proves it on v4.32; proven facts live in
[`protocol/brx-protocol.md`](../protocol/brx-protocol.md) and [`manual/dev.md`](manual/dev.md).

## Lane: brx1, orchestration
**State (2026-11-24):** the 2026-11-22 bench is recorded (log 2026-11-22, `bench-plan.md` *Next sitting, start here*).
Phones ran a local 0.4.46 (main `192d7b326`, not published); the rig emitter now runs main's `ir_emit.ino`. Closed:
F449, F541, F50, F3, F511. PASS: P19 (F640 (2)(3)), SR5 part 3, the SR23 tap cases. CONFIRMED: F322 for protocol 10
(the victim sends a second word), F264's code read. F678's fix is REFUTED on hardware (the X17 stop swallows
"Shields charging"), so F678 is back at the desk. F545 waits on Tony (brx1 recommends no warning). New rows: F681 and
F683 to F687 (F682 was taken by the voice pick).
brx-desk-1122 built F681, F678, F687 and F684 (landed `4cefe5c34`, bench steps 108 to 110), closed F683 (a recorder
artefact), and built F685 option (a): t15 ships empty and the phone plays the heal line (step 111).
brx-desk-emu (2026-11-24, `aa4e1739a`) ran the gun-logic steps on the emulator: F533 and F416 closed, NEXT steps 4,
5, 6, 9, 11 and 20 are off the bench. F128 and F691 are new desk work, not yet given to a lane.
**Next:** the next sitting: APK and Stick reflash, item 4's open steps, steps 108 to 111, P22,
F322's two-gun check.
**Blocked:** B21 on the MacBook; publishing waits for Tony.

## Lane: brx2, tooling, the test system, CI and the docs structure
**State (2026-11-02):** the balance review (`mcp/tools/balance_review.py`, skill `balance-review`) judges a change
on the scenario list in its `SCENARIO_VERSION`; Tony's decisions are in `docs/balance-decisions.md`. The 2026-11-01
bench and the evening game are recorded in [`bench-plan.md`](bench-plan.md) and the log; the game's issues are
F642 to F656. F643, F644 and F657 have desk fixes; F651's proposal waits on Tony. MC holds every laptop awake (F660). The HUD's melee-ready fist (F665) and Domination's row of hills (F666) are built.
The local gate splits Python into `mcp-core`, `mcp-docs` and `mcp-sim` (F626).
The gun model `app/src/gunmodel.js` replays the 2026-11-08 captures; `gun-model-phone.test.mjs` holds the engine to it, with SR17 and SR18 known red until brx5's swap fix lands. It now has the t14 floor and the rebind delay (F668 lists the rules to bench; SR20, SR21).
**Next:** F660 on the MacBook and a Windows-native start; then NEXT in `bench-plan.md`, and the balance review when
brx3's F575 heat fit asks for it. R4/T5 read-only research is authorised; flashing needs a decision first.
**Blocked:** nothing.
## Lane: brx3, releases and Mission Control
**State (2026-11-08):**
- **The Codex pass on compile and balance wiring (2026-11-07):** `935b8f213`. An R2 pull after the timer is crisp, the
  sim's burst rest runs from the release, and a kill on a burst's last round releases once. R2 stays off (Tony's call
  after the HE bench).
- **The Shotgun chain on the balance sheet:** `e1c0f937c` (wording only; no verdict moved).
- **The 2026-11-08 bench close:** recorded (log 2026-11-08). F647 and F645 are closed. The ALT lockout, ALT ignored
  while the trigger is held, the `$AMMO` write's answer and the refused melee swing are in `protocol/` and the manual.

**Next:** the next sitting starts from `bench-plan.md` → NEXT GAME PREP → *Start here*. Otherwise wait for brx1.
**Blocked:** none.

## Lane: brx4, the engine and the StickS3
**State (2026-11-14):** the swap-rule docs are landed (`ac0b6341b`, `173a8e598`). The Stick drives the SK6812 LED
strip on the Grove port: bench commands, a 300 mA cap and an LED team palette (bench-proven on G9), the role patterns,
and `STRIPPOWER EXT` (2000 mA, the strip on a U151 from the bank). stick.py has a build lock and a 30 min limit.
**Next:** whatever brx1 assigns. Bench: the role patterns on a live hill, the U151 wiring, a current reading.
**Blocked:** none.

## Lane: brx5, cross-language seams and the stage
**State (2026-10-27):** F574 (the mc-play vite proxy on IPv4), F512 (`mc-play` is a blocking CI gate), F624 (the
lander resolves an index-only FOLLOWUPS conflict) and F627 (CI's Python job split into `mcp`, `mcp-extras` and
`mcp-sim`, with `run_tests.py --group`) are landed. Now: the doc-rot apply lane for status, archive and privacy.
**Next:** whatever brx1 assigns. `fix/koth-dense-adverts` (`wt-dense`) is still held for its own labelled-APK A/B.
**Blocked:** none.
## Lane: brx-desk-reds, the red MVP desk rows (under brx1)
**State (2026-11-16):** the seven red rows are closed or on the bench (P5, P9, P16, P17). Batch A: F639 and F665
closed, F640 (2)(3) on bench P19. Batch B: F674 closed, F671 and F675 on bench P20 and P21; F677 holds the leftovers.
**Next:** nothing; the lane is done. **Blocked:** nothing.

## Lane: brx-row-triage, the MVP BENCH rows (2026-11-16)
**State (2026-11-16):** every MVP BENCH row has a verdict (log 2026-11-16). Seven closed; 89 left, each in
`bench-plan.md` *Start here* in rig order.
**Next:** none; a new desk lane takes F453, F444 and F463 step 1. **Blocked:** none.

## Lane: brx-desk-three, F453, F463 step 1, F444 (2026-11-16)
**State (2026-11-16):** landed: the Stick claim ack (F453, A90), the play-queue stun jump, every on-gun clip timed
(F463 step 1) and the enemy-captured HUD card (F444). Log 2026-11-16 brx-desk-three.
**Next:** the bench rows: F453 (NEXT step 76), F463 step 1, F444. F678 (the dropped TTL line) is for brx1 and Tony.
**Blocked:** none.

## Lane: brx-desk-four, F678 and F677 (2026-11-16)
**State (2026-11-16):** F678 built (the stun expiry stops X17), on the bench as NEXT step 108. F677 closed: a cleared
phone station gets `clear_station`, a phone hill reads `end_age_ms`, MC holds clears in play, the list is bounded.
**Next:** bench step 108; F679 (the late END and MC's max tally) for brx1 to route. **Blocked:** none.

## Lane: brx-desk-emu, bench steps answered at the desk (2026-11-24)
**State (2026-11-24):** every open bench step sorted EMU, STAGE or HW (`~/lanes-2026-11-24/emu-triage.md`, outside the
repo). The frozen emulator answered NEXT steps 4, 5, 6, 9, 11 and 20; F533 and F416 closed; SR13 and F668 shorter.
About 70 bench minutes less. The emulator does not match the gun on heat (F575). Log 2026-11-24.
**Next:** F128 and F691 are desk rows (brx4, brx2). brx1's Blocked line on the two spawn rows is stale. **Blocked:** none.

## Lane: brx-stick-wifi
F692, F693: log 11-29; bench P23, P24

## Lane: brx-desk-swap, the P0 swap desync (2026-11-29)
**State:** fixed at the desk (log 2026-11-29, F650). **Next:** bench SR24. **Blocked:** nothing.

## Lane: brx-field-1206, the 2026-12-06 field fixes
**State (2026-12-06):** the seven fixes from the field game are built on branch `brx-field-1206` (log 2026-12-06):
F694 (RE-ARMING during the headset wait), F695 (lock evidence survives a force close), F696 (192.168.8, own /24, a new
sweep on network up), F697 (loud new identity, QR and mDNS follow a moved address), F698 (honest preflight, A92),
F699 step 1 (REJOIN WI-FI), F700 (KIT gun sticker). The UI parts wait for Tony's storyboard signoff before landing.
**Next:** bench P25, P26, P27. **Blocked:** F699 step 2 (a native rejoin needs the field Wi-Fi password): brx1 decides.

## Start here

1. **Next sitting:** the NEXT sheet in [`bench-plan.md`](bench-plan.md); record evidence and promote or close each row
   from the result.
2. **Desk:** B21's iOS compile on the MacBook (`.claude/skills/iphone-build`).
3. **Decisions for Tony:** the FOLLOWUPS MVP DECISION group.
4. **Only after MVP:** [`post-mvp.md`](post-mvp.md) is the roadmap; nothing there is scheduled.

If Tony is not at the bench, prepare the decision packet and read the exact FOLLOWUPS methods; do not invent a new
implementation for a bench-gated row.

## Machine state

MC is `mcp/` on 8765/8766 serving `webapp/mc/dist`; rebuild before starting and restart between matches
(`ss -ltn | grep 876`). Launch with `setsid nohup ../.venv/bin/python -m brx_mcp.mc --advertise <mc-lan-ip> --bench-volume 65`
(S58 powerups are on by default; add `--no-powerups` to turn them off). Shields recharge only on the Shields preset (armour 0). WSL runs Python/no-hardware MC,
Windows drives BLE, and the MacBook is the field target. Never modify stock firmware.
