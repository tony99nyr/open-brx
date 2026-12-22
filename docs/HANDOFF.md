# Handoff: Open BRX
**State as of 2026-12-06.** This is the current truth; history is `git log -p -- docs/HANDOFF.md`.
Open MVP work is [`FOLLOWUPS.md`](FOLLOWUPS.md) (desk, bench, decision); ideas and the roadmap are [`post-mvp.md`](post-mvp.md);
what is done is [`archive/followups-closed.md`](archive/followups-closed.md). The bench order is [`bench-plan.md`](bench-plan.md).
What 1.0.0 ships is [`release-1.0.md`](release-1.0.md); the roadmap after it is [`post-launch.md`](post-launch.md).
Update only the lane you worked.
## State of main (2026-12-06)
**App 0.4.50 is the last published build** (`app-v0.4.50`, 2026-12-07). Publishing waits for Tony's own go. The next
bench is the Sunday AM sheet at the top of [`bench-plan.md`](bench-plan.md) (2026-11-01), then NEXT, "the bench after 0.4.30": every MVP BENCH row in rig order;
each step cites the sheet that holds its procedure. Reflash every Stick from main before a Stick step. The iPhone X
build (B21 iOS half) is Tony's MacBook step, `.claude/skills/iphone-build`. The 2026-10-17 field report
([`field-2026-10-17.md`](field-2026-10-17.md)) is closed at the desk; its evidence bundle is unscrubbed and stays off
the repo and off public issues. Tony's balance calls are in [`balance-decisions.md`](balance-decisions.md).
Every firmware fact from the drive is a disassembly reading until a bench proves it on v4.32; proven facts live in
[`protocol/brx-protocol.md`](../protocol/brx-protocol.md) and [`manual/dev.md`](manual/dev.md).

## Lane: brx1, orchestration
**State (2026-12-21):** the launch-prep lanes (bench prep, release prep, launch prep, onboarding, site review, site
video, weapons gate) all landed (log 2026-12). Tony: the Breacher is not MVP; F701 and F712 moved to `post-mvp.md`,
and a secondary that named only a hidden support weapon turns off. CI's balance review chunks have a 600 s cap.
**Next:** the THIS WEEK sheet in `bench-plan.md`; p42 (the old app name) waits for the store name.
**Blocked:** Tony: the Play and Apple accounts, the launch-plan decisions, the app name.
## Lane: brx-site-review, accuracy of the public site
**State (2026-12-20):** every page the site builds was checked against main and the bench evidence, and the fixes
landed (log 2026-12-20). The weapon lines follow the F712 enabled list (13 in the game, five classes). F720 is
closed. **Next:** F721 (MC alerts name a missing control) is a UI row for any lane; re-check the weapon lines when
`weapons.json` hides or shows a weapon.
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
- **The Codex pass on compile and balance wiring (2026-11-07):** `1f2daff9c`. An R2 pull after the timer is crisp, the
  sim's burst rest runs from the release, and a kill on a burst's last round releases once. R2 stays off (Tony's call
  after the HE bench).
- **The Shotgun chain on the balance sheet:** `ed6202491` (wording only; no verdict moved).
- **The 2026-11-08 bench close:** recorded (log 2026-11-08). F647 and F645 are closed. The ALT lockout, ALT ignored
  while the trigger is held, the `$AMMO` write's answer and the refused melee swing are in `protocol/` and the manual.

**Next:** the next sitting starts from `bench-plan.md` → NEXT GAME PREP → *Start here*. Otherwise wait for brx1.
**Blocked:** none.

## Lane: brx4, the engine and the StickS3
**State (2026-11-14):** the swap-rule docs are landed (`92492ae1b`, `000d80b5c`). The Stick drives the SK6812 LED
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
## Lane: brx-stick-wifi
F692, F693: log 11-29; bench P23, P24
## Lane: brx-field-1206
F694 to F700 and CONNECT AND SYNC (F699, A93): log 12-06; bench P25, P26, P27
## Lane: brx-chaos-10p
Chaos at 10 to 20 players on real kits, field 12-06 faults: log 12-08; F701, F702, F703 open
## Lane: brx-chaos-fix
F703 (late join after a restart) and F702 (clock step at the gate) fixed: log 12-08; F704 open
## Lane: brx-desk-follow
F705, F704 and p26 (land status offline) fixed: log 12-11; F706, F707, F708 open
## Lane: brx-weapons-gate
Untested weapons disabled (13 on, 13 off; the Breacher newly off), compile refuses a hidden weapon: log 12-20; bench F712. F713 closed (a hidden fixed weapon with no sibling becomes a player pick)

## Lane: brx-site-video
A 58 s highlight video on the landing page (real MC, HUD and photos), source in `site/video/`: log 12-21; F726 open

## Lane: brx-bench-prep
The 2026-11-29 bench recorded, every bench row read and simulated, the sheet THIS WEEK in bench-plan: log 12-20; F709, F710, F711 open

## Lane: brx-onboarding
Newcomer path (npm only, quieter start, Getting started): log 12-20; F723 closed 12-21; Mac double-click untested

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
