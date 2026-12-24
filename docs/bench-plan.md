# Bench plan: every open bench step, and the desk work that gates it

Updated: 2026-12-23. **Open this file first at the bench.** How a live bench run works with Tony (who drives
the tools, the "1" reply, the recorder at the end): the [`bench-session` skill](../.claude/skills/bench-session/SKILL.md).

The next sitting is THIS WEEK ([below](#this-week-the-sitting-of-2026-12-21-in-this-order)): every open MVP bench row, in rig order,
each with the simulator result the bench confirms. NEXT GAME PREP, the Sunday AM sheet and NEXT below are the older
orders; THIS WEEK wins where they differ, and the procedures stay in them.

This file holds the ORDER only. Each step points to the sheet section or the FOLLOWUPS row that holds the procedure.
Do not copy a procedure into this file. When a sitting ends, strike its steps here (the skill's close, step 4).

## THIS WEEK: the sitting of 2026-12-21, in this order

Written 2026-12-20 by brx-bench-prep against main `3799e7633`. Tony's rule (2026-12-20): a simulator runs on every step
first, and the bench only confirms. So each step names what the sim predicts; a step with no sim says why. The sims:
the frozen firmware emulator (private), the stage and the app tests, chaos, the Stick host sim and tests, and the
balance sim. Their verdict tables and the 2026-11-29 bench record: [log 2026-12-20](experiment-log/2026-12.md).
"step N" is a step of NEXT ([below](#next-the-bench-after-0430-2026-10-26)); a P or SR is a row of the tables below.
Each block runs 🔴 and 🟠 first. About 21 h 40 min in all, so several sittings: blocks 0 and 1 (about 2 h 25 min) come first.

**Not on this sheet until a desk fix lands:** F681 and F678 (step 108) and F463 wait for F709 (a stun hit mutes the
gun's `$PLAY` for 6 to 7 s; the cause is known, and step 112 picks the fix). F684 (step 110) waits for its desk remainder. F659 is desk work, and F710 is a decision row.

**0. Before Tony sits down (agents, about 60 min of his time for the Sticks).** P3: install the local bench APK
0.4.51 (main `3799e7633` plus a version bump, not published) on every phone. P1: reflash every Stick from main (the
firmware compiles: 1830319 bytes). Start MC from the main checkout with `--bench-volume 65`. The table list and the
first commands are outside the repo (the bench folder's checklist).

**1. One gun, its phone, MC and the rig emitter (about 85 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| SR24 | 🔴 F650, F277 | 10 | Emulator: the 2026-11-29 desync comes back when the bind lands early; with the bind held until the refill, the AR refills (32, 376) and fires slot 1. `swap-mid-reload.test.mjs` 6 of 6. Confirm: no `gun fired slot` line in AR and Energy Rifle runs; does a warm Energy Rifle refill or vent? |
| P25 | 🔴 F694 | 5 | Stage: a locked gun with the link down and the headset `joining` shows KEEP POWER ON and RE-ARMING (`gun-lock.test.mjs`, `headset-join.test.mjs`). Confirm by eye on a real power-cycle: never "YOUR GUN HAS STOPPED". |
| SR13 | 🟠 F650, F663 | 3 | Emulator: `$TMP` reads accuracy 100 at once; stage F663 tests pass. Confirm: three holds, the release-to-crisp time over BLE (about 160 ms). |
| 42 | 🟠 F459 | 10 | Stage: the stun deadline survives a relink, one re-arm at the window end. No sim of the gun's restore. Confirm: no shot during the stun, then shots with the live counts. |
| 32 | 🟠 F563 | 15 | Stage: the reconnect rests after 30 tries outside a match. No sim of battery. Confirm: the battery delta with the gun off. |
| 30 | 🟠 F340 | 5 | Stage: the picker is blocked with Location off on API 30. Confirm on the Android 11 phone. |
| 31, 99, 100 | 🟠 F293 | 30 | No sim: the loop is radio, cause unknown. Confirm: no link loop in any run. |
| 50 | 🟡 F296 | 5 | No sim (eyes). |

**2. One gun on the laptop MCP, no phone (about 230 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| 7 | 🔴 B26 | 10 | No sim: the emulator has no headset. Local play with no headset. |
| P13 | 🟠 F661 | 85 | Balance: three blasts kill Standard (1074 ms), four kill Shields; the gun locks on blast 8 (heat 91 after 7, 104 after 8). The range numbers rest on the unmeasured range table (F606). ES0 to ES5. |
| 12, 15 | 🟠 F272 | 30 | No sim: lock-ups need real BLE. The screamers sheet. |
| 13 | 🟠 F269 | 40 | Emulator: the A7 gun half passed on 2026-11-24. A8 and A8b stay. |
| 14, 15 | 🟡 F274, F270 | 40 | No sim: soaks. |
| F668 | 🟠 F668 (f) | 10 | The emulator does not model rule (f) (it needs a phone). Rule (h) passed on it. |
| F637 | 🟡 F637 | 10 | Emulator: no `$START` gives a zeroed `$LCD` without a headset. Confirm: a real power-on with the headset off, then on. |
| 8 | 🟡 S10 | 5 | No sim (eyes, 60 s hold). |
| 10 | 🟡 F282 | 10 | Optional. No sim (flash and sound). |

**3. Two guns on the laptop MCP and the rig receiver (about 140 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| 33 | 🟡 F618, 🟢 F686 | 35 | Balance: against 45 HP, the AMR needs 5 hits (about 1.6 s), the Burst Rifle 7 (2.6 s), the USP 9 (2.2 s). Count hits per word (F686). |
| 102 to 106 | 🟠 F575 | 60 | No sim: the emulator does not match the gun on heat. Data for Tony's F575 call. |
| 35 | 🟠 S57 | 25 | No sim (IR gun to gun). |
| 34 | 🟡 F515 | 10 | Compare a CLI-armed gun with MC's frames. |
| 107 | 🟡 F641 | 10 | No sim: the emulator has no headset. |

**4. Two guns, both phones, MC and a phone station (about 65 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| 38 | 🔴 F438 | 10 | Stage: an own-id `$HIR` gives the damage back with `$LIFE`, no death. Confirm with a real bounce. |
| 44 | 🟠 F436 | 10 | Stage: the phone re-sends the equip. The gun's ignore-first-change is firmware: trials 2 and 3. |
| 43 | 🟠 F460 | 5 | Stage: an echo never moves the trigger, ALT or swap. Confirm a real revive magazine echo. |
| 40 | 🟡 F298 | 15 | Balance: pool 150; the shield starts to refill 6.5 s after the last hit and is full about 9.5 s after it. |
| 41 | 🟡 F461 | 10 | No sim: count lost fill `$HP` on the gun. |
| 51 | 🟢 F592 (1) | 10 | No sim (load over two guns). |
| 36, 46 | 🟡 F395, F21, F442, F396 | 6 | Eyes only. |

**5. Hills and stations in a 12 m hall (about 110 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| 56, 65 | 🔴 F440 | 25 | Chaos: a binary circle, 2 s median, 4 s grace. The 8 dB phone asymmetry is radio. Tony picks the advert power after. |
| P9 | 🟠 F648 | 20 | Chaos: a hill that missed arming takes the newest game byte and warns. Confirm: Bluetooth off and on mid-match. |
| 56, 57 | 🟠 F383 | 20 | The default -78 reaches Stick and phone hills. RSSI is radio. |
| 54 | 🟠 F525 | 10 | Chaos and stage: the latch goes within 2 s of the last advert. |
| 55 | 🟠 F526 | 10 | Stage: the player claims the free station. Two real stations. |
| 59 | 🟠 F345 | 10 | The threshold is -57 per platform. Walk in at about 3 m. |
| 60 | 🟠 F443, F365 | 8 | Lock logic in tests; the holds on glass. |
| F444 | 🟠 F444 | 5 | Chaos: the badge fires at capture start. Eyes on the enemy-captured card. |
| 62 | 🔴 F464 | 0 | Skip unless a labelled dense-advert APK exists (chaos: about 29 of 200 stray captures). |

**6. The Sticks, after P1 (about 255 min).** The host tests (22 files) and `stick_sim.py` (69 scenarios, 0 flagged)
pass on main; each step keeps only its radio, Wi-Fi, flash or eyes part.

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| P23 | 🟠 F692 | 12 | Host: migration keeps the old network, the pick takes the strongest saved one. Confirm: the router off, the Stick falls to the other network in about 30 s. |
| P24 | 🟡 F693 | 10 | No sim of the real LiPo curve. |
| 64 | 🔴 F434 | 35 | STATUS reads -45 by default. Confirm the 4 dB margin each way at 30 cm and 3 m, both phones. |
| SR22 | 🔴 F650 | 5 | A Stick Rockets powerup: a double ALT after a heavy. |
| P2 (2, 5) | 🟠 F642 | 10 | Host: the dial order and last good. Confirm real mDNS (not with MC under WSL) and a reboot rejoin. |
| P6, P18 | 🟠 F658 | 21 | Host: the hill follows live-bit players of the newest game. Confirm on real BLE with two phones. |
| P7 | 🟠 F666 | 15 | Chaos: points equal the owner timelines through drops; host: `own_ms` rises. Three real hills. |
| 67 | 🟠 F417 | 20 | One award per spawn. A true two-phone race. |
| 66 | 🟠 F399 | 12 | The Stick leg adds about 0.1 s. Nine real claims within about 1 s. |
| 76 | 🟠 F453 | 10 | Claim kept until acked, resent every 2 s. Pull Wi-Fi mid-claim. |
| P20, H7 | 🟡 F671, F673 | 11 | Host: UNASSIGNED on the clear; the amber blink. Carry-out part and eyes. |
| 71 | 🟠 F391, 🟡 F504 | 5 | Host: a restart keeps the lock. One power cycle on real flash. |
| 74, 75 | 🟠 F374, 🟡 F386 | 19 | Host: the arm starts UNKNOWN; freeze at MATCH OVER. Carry-out A/B/A and a powerup match. |
| 70, 73 | 🟠 F388, F389 | 12 | Host: the lock refuses RANGE; the drop gate. One real hold each, the socket leaves :8766. |
| 58 (c) | 🟠 F452 | 2 | About 0.4 ms a 64-player flood against a 250 ms tick (arithmetic). One serial timing print. |
| P21 | 🟢 F675 | 3 | Host: four distinct idle floors under 300 mA. Eyes. |
| 78 to 81 | 🟡 F519, F521, F508, F392 | 21 | Host covers the logic; real buttons, IR beacon every 5 s, a glance, the F392 repro. |
| 77, 83 | 🟡 F353, H8 | 30 | No sim: advert jitter and drain. |
| P15 | A88 | 70 | Optional, before a Domination game: HT1 to HT5. |

**7. The field network, on the travel router (about 40 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| P26 | 🟠 F696 | 10 | Chaos and tests: the sweep finds MC on 192.168.8.x. Confirm the real phone's own address and the sweep. |
| 86 | 🟠 F311 | 20 | No sim of Android's Wi-Fi stack. |
| 87 | 🟡 F309 | 10 | MC counts a phone covered only on tunnel and cellular. Confirm the plugin's real `connectionType`. |

**8. Outdoors, 25 m or more in shade (about 275 min).** The balance sim reads no t2, t13 or distance: it predicts
the damage once a word lands, not the reach.

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| P27 | 🟠 F699 | 25 | Chaos: MC converges after late flushes. No sim of Android's BSSID block. |
| 88 | 🔴 F232 | 30 | No sim: every pull has the same odds in the sim. |
| 89, 90 | 🟠 F580, 🟡 F308 (3) | 40 | Balance: a Shotgun pull is 39 with both words, 19 with the gun word only (3 pulls against 7). Record where each word drops. |
| 93 | 🟠 F231 | 45 | Balance: the Shotgun rules hold while the headset word lands at close range. Tony's t2 call after. |
| 91 | 🟡 F606 | 15 | Any change of hits with t2 or distance is new: the sim's range table is invented. |
| P11 | 🟠 F649 | 35 | At night. Balance: 2 swings kill Standard, 3 kill Shields. |
| P12 | 🟠 F662 | 85 | HE1 to HE5, data for Tony's recoil call. |

**9. The MacBook (about 45 min).**

| step | row | min | the sim says; the bench confirms |
|---|---|---|---|
| P5 | 🔴 F643 | 10 | No sim (the Mac firewall). Only when MC runs on the Mac. |
| 95 | 🟠 B21 | 30 | **Before the release:** the iPhone X build (`.claude/skills/iphone-build`). |
| P17 | 🟠 F660 | 5 | Every branch prints one `keep-awake:` line (`test_mc_keepawake.py`). The Mac, and one Windows-native start. |

**Before the release, outside this sheet:** the Android store build (an App Bundle) and the Mac builds are lane
brx-release-prep's. **No bench minutes:** P16 (F644, F657) through a whole game; the watches of F264 (step 39),
F157 (step 94), F226 and F640 (1).

## NEXT GAME PREP: one sitting, in this order (2026-11-02)

The order Tony works in before the next game. Each step links the sheet or row that holds its procedure; this list
does not repeat it. **Before a game** means a game cannot run well without it. **Can wait** means a later bench sitting.
Build everything from current main: the F645 and F650 fixes are merged, so one APK from main serves the SR sheet too.
About 3 h 48 min for the before-a-game part with the Mac, Domination and phone-hill steps (the rest of the SR sheet is
23 min of it, the A88 sheet 70); about 3 h 30 min more for the rest.

**Next sitting, start here (2026-11-22).** Build the APK from main (P3) and reflash the Sticks (P1), then go on with item 4 below: SR24 first (the P0 swap desync of 2026-11-29, 15 min), P22 (F682), step 25 (F277), 30 (F340), 31 (F293) with 32 (F563) beside them, P4 parts 3 and 4 (F659) and P9 (F648). Then steps 108 (F681 and F678), 109 (F687), 110 (F684) and 111 (F685), once their fixes from brx-desk-1122 are on main, and F322's two-gun check in item 5.

**Off the bench on 2026-11-24 (brx-desk-emu, the frozen firmware emulator and the stage; log 2026-11-24).** Steps 4 (F668 (h)), 5 (F277), 6 (F592 part 2), 9 (F128), the optional 11 (F308 part 4) and 20 (F533 and F416, both closed) are answered at the desk, and SR13 and F668 are shorter: about 70 min less. The emulator does not match the gun on heat (F575), so steps 102 to 106 stay. The sort of every open step by what a simulation can answer is in `~/lanes-2026-11-24/emu-triage.md` (outside the repo).

Done on 2026-11-22 (phones on a local 0.4.46, main `85ad5c1aa`; results: [`experiment-log/2026-11.md`](experiment-log/2026-11.md), 2026-11-22): steps 16, 17, 18, 20 (F541's tap half), 26, 27, 28 and 29, P19, step 108 (F678 REFUTED), SR5 part 3 and the SR23 tap cases. The IR rig emitter now runs main's `ir_emit.ino`.

**The list below (rewritten 2026-11-16 by the bench row triage).** Done on 2026-11-08: P4 parts 1 and 2, MN1 (partial),
SR1-SR5 parts 1-2, SR9-SR12, SR14 and SR15. Done on 2026-11-14/15 (phones on 0.4.41, 0.4.43 and 0.4.44; results:
[`experiment-log/2026-11.md`](experiment-log/2026-11.md), 2026-11-14/15): SR6, SR7, SR8, SR16 (B), SR17 (a) to (e),
SR18, SR19 (a) to (d), SR20, SR21, the SR23 hold case, the strip hill H1 to H6, PU, and P2 parts 1, 3 and 4.

The triage of 2026-11-16 read every MVP BENCH row against main. It closed seven rows: F548 and F542 as superseded,
and F379, F538, F567, F397 and F562 as duplicates (the archive has the evidence). NEXT steps 1, 19, 23, 47 and 72 now test
nothing open. The list below holds every open MVP BENCH row, in rig order, so the rig changes as few times as possible.
A "step" is a NEXT step and a "P" or "SR" is a step of this file; each one cites the row or sheet that holds its
procedure. The minutes come from those steps. The total is about 25 h 50 min, so it takes several sittings.

1. **Build and flash (about 70 min).** P3, the APK from main on every phone (the 0.4.44 phones lack `ba3d4e53d`'s
   phone hill END change). P1 (step 63), every Stick from main. The IR rig emitter was reflashed on 2026-11-22 (F449 closed).
2. **One gun on the laptop MCP (about 160 min).** Steps 7 (B26), 8 (S10), 12 to 15 (F272, F269, F270, F274: the
   screamers sheet, 130 min). F637 on one gun (10 min, its row: power on with the headset off, then on). F668 (f) only,
   the emulator's cross-check (10 min, its row). Optional: step 10 (F282). Off the bench on 2026-11-24 (the emulator):
   steps 4, 5, 6, 9 and 11.
3. **One gun and both rig boards.** Done 2026-11-22: steps 16 (F449), 17 (F322) and 18 (F264). F322's open half
   (does the victim's second protocol-10 word hit a neighbour) needs two guns: run it in item 5.
4. **One gun, its phone, MC and the rig emitter (about 85 min).** Done 2026-11-22: SR5 part 3 and the SR23 tap cases
   (F650), P19 (F640), step 20's F541 tap half, 26 (F511), 27 (F50), 28 (F545), 29 (F3) and 108 (F678, REFUTED).
   Open: SR24 (F650 and F277, the P0 swap desync of 2026-11-29, 15 min, before any other swap step), SR13 (F650,
   3 min), 25 (F277), 30 (F340),
   31 (F293), 108 to 110 (F681, F678, F687, F684), with step 32 (F563) beside them. P22 (F682, the KIT voice pick,
   5 min). P25 (F694, 10 min). P4 parts 3 and 4 (F659) and P9 (F648).
5. **Two guns on the laptop MCP and the rig receiver (about 110 min).** Steps 33 (F618), 34 (F515), 35 (S57) and
   107 (F641). F322's two-gun check (5 min, its row). Steps 102 to 106 (F575, 60 min) use the same rig; F575 is a decision row. The emulator cannot replace them: it does not match the gun on heat (F575, 2026-11-24). Step 101 (F638) is closed: the SMG stays hidden (F661).
6. **Two guns, both phones, MC and a phone station (about 135 min).** Steps 36 (F395, F21), 38 (F438), 40 (F298,
   S57), 41 (F461), 42 (F459), 43 (F460), 44 (F436), 45 (F447), 46 (F442, F396), 48 (F463), 49 (F536), 50 (F296)
   and 51 (F592 part 1). F444 waits for its enemy-captured card (desk) before its bench.
7. **Hills and stations in a 12 m hall (about 105 min).** Steps 54 (F525), 55 (F526), 56 and 57 (F440, F383),
   58 (F452 (c)), 59 (F345), 60 (F443, F365) and 61 (F448). Step 62 (F464) only with a labelled dense-advert APK.
8. **The Sticks (about 400 min).** SR22 with a Stick Rockets powerup (F650, 5 min). P2 parts 2 and 5 (F642, which
   holds F397's check). P18 (F658's powerup and respawn Sticks). H7 (F673). P20 (F671) and P21 (F675). P23 (F692, saved networks), P24 (F693, battery). P6 (F658), P7 (F666) and P15 (A88). Steps 64 (F434),
   65 (F383, F440), 66 (F399, F380, F425), 67 (F417), 68 (F450), 69 (F345), 70 (F388), 71 (F504, F391),
   73 (F389), 74 (F386), 75 (F374), 76 (F453, a baseline: the fix is not built), 77 (F353), 78 (F519), 79 (F521),
   80 (F508), 81 (F392), 82 (F398) and 83 (H8). Optional: step 84 (F452 (b)).
9. **The field network (about 65 min).** Steps 86 (F311) and 87 (F309). P26 (F696, F697, the travel router) and P27
   (F699, outdoors, REJOIN WI-FI).
10. **Outdoors, 25 m or more in shade (about 370 min).** Steps 88 (F232), 89 (F580, F308 part 3), 90 (F580),
    91 (F606), 92 (F275) and 93 (F231). P11, MN2 and MN3 at night (F649). P12, HE1 to HE5 (F662's numbers).
    P13, ES0 to ES5 (F661).
11. **The MacBook (about 35 min).** Step 95 (B21), P5 (F643, only when MC runs on the Mac) and P17 (F660; it also
    wants one Windows-native start).
12. **No bench minutes.** P16 (F644, F657) through a whole game. Step 39 (F264, a live stall if one occurs),
    step 94 (F157, after a field match) and the F226 watch (a phone reload during an ordinary overheat).

The IR rig emitter board runs main's `hardware/esp32-ir-bridge/ir_emit.ino` since 2026-11-22 (`--gap` acks 25 bits).
With the rig about 1 m from a headset, one word sometimes lands twice on two sensors (F686): count hits per word.

| # | when | minutes | step | procedure |
|---|---|---|---|---|
| P1 | before a game | 40 | Reflash all 6 Sticks over USB from main (about 6 min a Stick; MC has seen 3 of them, and the other 3 have never joined, so they likely need the first-flash download mode and their Wi-Fi set), one Stick on USB at a time (auto-detect refuses two). Old firmware has no F642 self-discovery and no F658 scope check, live-bit follow or `own_ms`, so P6 and P7 fail without it; it also misreads advert byte 6, so powerup claims go to nobody, and it advertises no A88 hill tally (P15). Phones may get the new APK (P3) before this step; the Stick steps P2, P6, P7 and P15 must follow it. Until the reflash, do not use a Stick as a station in a match: an old Stick misreads byte 6 of a new phone's advert, so its powerup claims go to nobody. Commands and the post-flash check: [P1 in detail](#p1-in-detail-the-stick-reflash) below. | [NEXT step 63](#next-the-bench-after-0430-2026-10-26) (the control and the pass); [`hardware/m5sticks3/README.md`](../hardware/m5sticks3/README.md) → *The fast loop* (`stick.py flash`) |
| P2 | before a game | 15 | **Parts 1, 3 and 4 PASS 2026-11-14; parts 2 and 5 still open.** F642 on one Stick: (1) a typed address that is absent, then the log shows typed, (2) mDNS, (3) the subnet scan, (4) a welcome and "last good saved"; (5) a reboot rejoins through the last good MC. A moved MC is found again (one Stick is enough). Then power the other two and see each one join MC. | FOLLOWUPS F642 |
| P3 | before a game | 20 | Build the APK from a main checkout and install it on every phone, one phone at a time. It need not wait for P1 (see P1). The iPhone build needs the MacBook. | [`app/README.md`](../app/README.md) (`npm run android:install`); the iPhone: `.claude/skills/iphone-build` |
| P4 | before a game | 5 | Parts 1 and 2 PASS 2026-11-08 (all three phones joined by themselves); parts 3 and 4 are still open. F659. (1) The black phone, with its stale `:8765` address, joins MC by itself. (2) Each other phone joins by itself. (3) A phone this MC has never seen (or any phone on a fresh MC home) shows NEW PHONE JOINED on the console; a phone it already knows does not. (4) Every phone shows in the LOBBY before READY. | FOLLOWUPS F659 |
| P5 | before a game on the Mac | 10 | The Mac 5-step check, with the phone that could not ping on 2026-11-01 (F643). Skip it when MC runs on the PC. | [`mac-dev-runbook.md`](mac-dev-runbook.md) §1b, *5-step check* |
| P6 | before a game | 5 | Hill off: an FFA with hills turned off, with a Stick hill powered in the field. | FOLLOWUPS F658 (its hill-off bench line) |
| P7 | before a Domination game | 20 | F666: three Stick hills, a Domination game, two players. Check the target reads 1000 before START (a KOTH game before it can carry its hold target over, F666 item 6). Capture each hill once; an owned hill keeps scoring while contested; the console shows the score. The phone HUD shows one hill only for now (F666 item 2). | FOLLOWUPS F666 (open item 5), [`domination-design.md`](domination-design.md) §2 |
| P8 | before a game (P0) | 8 | Swap and reload: SR16, SR6, SR7 and SR8 passed on 2026-11-14/15; SR5 part 3 and the SR23 tap cases passed on 2026-11-22; SR13, SR22 and SR24 (P0, the 2026-11-29 desync) are still open. Zero desyncs is the pass. | [the swap and reload sheet](#next-game-swap-and-reload-the-torture-sheet-f650-f645) |
| P9 | before a game with phone hills | 20 | F648: arm a phone hill, toggle its Bluetooth off and on mid-match. Pass: it logs "the advert is down" and comes back with the point intact. Needs the APK from P3. Then a short KOTH match on that phone hill (10 min). | FOLLOWUPS F648 |
| P15 | before a Domination game | 70 | A88, the hill tally relay, HT1-HT5, after P1, P3 and P7. HT4 and HT5 need brx4's MC half of A88 on main (`config.hill_tally`). | [HT1-HT5](#next-the-hill-tally-relay-a88) |
| P10 | can wait | 5 | The near-miss flash colour (F68): Tony asked whether a recoil miss flashes the headset green. State the headset's team. Fire one magnitude-0 word from the IR rig at the worn headset, then one magnitude-100 word as the control. Tony reports each colour; the gun should buzz and play `H06` on the miss, with no `$HIR`. Then watch the headset return to its team colour within about 5 s (F68's eyes check). | post-mvp F68 |
| P11 | can wait | 35 | The night range, MN2-MN3 (outdoors in the dark). MN1 passed on 2026-11-08 (partial): a refused swing sends no slot-4 `$ALCD`, so the HUD's melee icon (F665) can trust it. | [MN1-MN3](#next-the-melee-swing-and-the-night-range-cut-f649-f580) |
| P12 | can wait | 85 | The hit effect of accuracy, HE1-HE5, plus the 25 m set-up. It decides F662's recoil numbers before the R2 flag goes on. | [HE1-HE5](#next-the-hit-effect-of-accuracy-f662) |
| P13 | can wait | 85 | The Energy Shotgun frame, ES0-ES5. It ships F661 (the row is hidden until then). | [ES0-ES5](#next-the-energy-shotgun-frame-f661) |
| P14 | in the game | – | The Charge Rifle play-test (F646, option A): include it in one TDM preset, and after that match ask the players how it felt. Note who carried it and their kills. | [`balance-decisions.md`](balance-decisions.md), 2026-11-02 |
| P16 | in the game | – | Watch two surfaces through a whole game (F644, F657). (1) The MC console updates by itself across match end, the recap and PLAY AGAIN, on every open tab, with no reload. Note each reload that was needed and what the tab showed. (2) After a KOTH match, the phone FINAL screen and the history headline the held time, with `KILLS n` under it, and the MC recap leads with hill time. | FOLLOWUPS F644, F657 |
| P17 | before a game on the Mac, and once on a Windows-native start | 5 | F660: `./start.sh` on the MacBook (and `start.cmd` on Windows, not WSL) prints one `keep-awake:` line that says held. On the Mac, unplug the charger before the start: the line warns about battery. Then leave the laptop idle for 15 min with the lid open: it does not sleep and the console still answers. | FOLLOWUPS F660; `mcp/brx_mcp/mc/keepawake.py` |
| P18 | before a game, after P1 | 25 | F658's two Stick checks. (1) A Stick powerup, MC-armed for game A, with its item taken in game A: start game B (a new byte) with two phones in range. Pass: the Stick follows B within about 10 s (`powerup.follows` in its status, `STATION_FOLLOWS` at MC), offers the item again on B's clock, and the first B claim lands on one phone only. (2) A Stick respawn station armed for an old game, listed as `respawn` in the new game's `config.stations`: a down player at the Stick respawns, with no re-arm. Control for (2): a game whose `config.stations` does not list it, where the same player does not respawn there. | FOLLOWUPS F658 |
| P19 | with one gun, its phone and MC | 10 | **PASS 2026-11-22 (0.4.46).** F640 (2) and (3): RESYNC on a gun power-cycled mid-match. Start a TDM match, fire some rounds from the primary, and take one hit. Power-cycle the gun and wait for the phone to reconnect. Press RESYNC on MC for that player. Pass: the player does not die, the life pool and the shield are kept, each magazine shows the count from before the power-cycle, and MC shows the RESYNC outcome `ok`. Control: the same RESYNC on a gun that did not reboot also shows `ok`. | FOLLOWUPS F640 |
| P20 | with the Sticks, after P1 | 15 | F671: MC's clear reaches the Stick. (1) Arm a Stick as a hill from MC, then clear it on ITEMS (`DELETE /api/stations`). Pass: the Stick screen shows UNASSIGNED within about 2 s, and its next status beat at MC shows station id 0. (2) Arm it again, carry it out of Wi-Fi, clear it, wait 1 min, bring it back. Pass: it shows UNASSIGNED within about 5 s of its reconnect. (3) Arm it again and remove it with `DELETE /api/nodes` in LOBBY. Pass: UNASSIGNED. Control: a Stick MC never cleared keeps its saved role across a reconnect. | FOLLOWUPS F671 |
| P21 | with the Sticks, eyes | 5 | F675: a 144-LED strip on the Grove port at the 300 mA cap. Set the owned-idle hill to red, yellow, blue and purple in turn. Pass: the four idle colours look different from each other, and the 60-LED strip looks as before. | FOLLOWUPS F675 |
| P22 | with one gun, its phone and MC | 5 | F682: the KIT screen VOICE pick, by ear. Build the APK and MC from a main that holds the voice picker; outdoor venue (head volume 90). Control: with the phone on KIT and the gun linked, tap the voice name once and confirm a line plays. Then tap the right arrow four times in about a second. Pass: the name steps at once, then ONE spawn or kill-confirm line of the last voice plays, as loud as an in-game kill line (not the quiet 30 diagnostic level); a tap on the name plays another line of the same voice; the console's KIT row shows the new voice; after READY UP and the push, a voice step is no longer offered, and nothing plays once ARMED. | [F682](FOLLOWUPS.md); contracts.md A91 |
| P23 | with the Sticks, after P1 | 15 | F692: a Stick saves several Wi-Fi networks. Tony types every `WIFI` command himself (a password never passes through an agent). Control: a Stick with one saved network (the one it had before the reflash) rejoins it and MC after a power cycle, as before, and `STATUS` shows `wifi_saved=1`. Then on one Stick: `WIFI <home-ssid> <pass>` and `WIFI <field-ssid> <pass>`; `WIFI LIST` shows both names and no password. (1) MC on the home network: the Stick joins MC. (2) Switch the home router off, with the field router on and MC on it. Pass: within about 30 s the serial log shows `WIFI scan: 1 of 2 saved networks visible; joining <field-ssid>`, and the Stick joins MC on the field network. (3) Switch the field router off and the home one on. Pass: the Stick moves back and dials the home MC through its last good MC (`MC dial last-good`). (4) `WIFI FORGET <field-ssid>`: `WIFI LIST` shows one name. | FOLLOWUPS F692; [`hardware/m5sticks3/README.md`](../hardware/m5sticks3/README.md) → *Saved networks* |
| P24 | with the Sticks, after P1 | 10 | F693: the Stick's battery, against its charge LED. Control: on USB, `STATUS` prints `battery_mv=` between 3300 and 4300 (a read that works). (1) A charged Stick (charge LED off or green), unplugged, settled 2 min: the strip glyph and STATS show 85 % or more, and the `battery=` in `STATUS` matches the screen. (2) A part-used Stick (about an hour on battery): the value sits between 20 and 80 % and holds within 3 points for 2 min, with no flicker. (3) MC's ITEMS row shows the same value. (4) A strip lit as an owned hill (STRIPPOWER not EXT) with Wi-Fi up: note `battery_mv` lit and dark; a large gap means a false LOW BATTERY mid-match. (5) A Stick on USB with its cell unplugged, if one can be opened: `STATUS` shows `battery=-1` or a value, and no LOW BATTERY screen. Note each `battery_mv`: it calibrates the curve in `battery_gauge.h`. | FOLLOWUPS F693; [`hardware/m5sticks3/README.md`](../hardware/m5sticks3/README.md) → *Battery* |
| P25 | with one gun, its phone and MC, in a live match | 10 | F694: the HUD during a locked gun's recovery. Control: the stage's `live-gun-locked-headset` shows the card. Set the lock on the phone over CDP (`engine.gunLocked = {at: Date.now(), match_id: engine.matchId}`, as the stage does), since a real lock cannot be forced. (1) In a live match, with the lock set, power-cycle the gun. Pass: within 3 s of power-on the HUD says YOUR GUN IS RESTARTING / KEEP POWER ON, and holds it through the headset wait (about 15 s) until the player is DOWN with the recovery. MC's card drops GUN STOPPED in that wait. (2) Keep the headset off after the power cycle: past the join cap the HUD asks for the power cycle again. (3) After a lock, force-close the app, reopen, join MC and let it pull the log: the uploaded log starts with a `gun lock evidence` block (F695). | FOLLOWUPS F694 |
| P26 | on the travel router, with MC and one phone | 10 | F696: discovery on 192.168.8.x. Control: the phone joins by the QR, as at the field. (1) Forget the MC address on the phone (fresh install or clear data), MC on the travel router: pass if the phone's log shows a sweep that starts with its own `192.168.8.x` and offers MC's JOIN row within about 30 s. (2) Start the app with Wi-Fi off, then turn Wi-Fi on: pass if a second sweep runs about 2 s after the network comes up and finds MC. (3) Move the Mac from the home Wi-Fi to the travel router with MC running: pass if MC prints `network changed: MC is now at ...` within about 10 s and the console QR shows the new address (F697). | FOLLOWUPS F696 |
| P27 | outdoors, the travel router, MC and two phones | 25 | F699: CONNECT AND SYNC. Set the field Wi-Fi name and password in MC (☰, Field Wi-Fi) and join both phones over the LAN first, so each holds it. Run MC on the Mac or native Windows, never WSL behind a port proxy: MC hands the password only to a phone in its own /24. Control: walk a phone out of the router's range and back once; note whether it rejoins by itself. After the button worked, repeat the walk-out in the next match: the phone must rejoin by itself (the app releases its join request when the network is lost). (1) Play a short match; walk out of range and back 4 times, so Android blocks the router. Back at MC, on the result screen: pass if CONNECT AND SYNC shows, and one tap shows WI-FI, Android's approval sheet (approve it), MISSION CONTROL, SYNCING N, then SYNCED, and MC's row shows the phone synced. (2) Repeat and refuse Android's sheet: pass if the Internet panel opens and the flow goes on after one tap on the field Wi-Fi there. (3) Turn MC off and tap: pass if the button ends on NO MISSION CONTROL · TAP AGAIN, and a tap after MC is back on runs the flow to SYNCED. (4) A phone on mobile data with the backhaul up: pass if the result screen shows no button. Note how many walks it took before the phone stopped rejoining by itself. | FOLLOWUPS F699 |

`$VOL,65` for every bench step. Keep the guns' sticker labels and any addresses out of notes that go into the repo.

### P1 in detail: the Stick reflash

From WSL, in an up-to-date main checkout. One Stick on USB at a time, with a data cable. Main builds at about 1.8 MB
(53 % of the app partition) and reports firmware `h8-0.4`; MC's floor is `h8-0.4`, so MC shows STICK FIRMWARE TOO OLD:
REFLASH IT (amber, it does not block) for any Stick not yet reflashed.

1. `python3 hardware/m5sticks3/tools/stick.py ports`: exactly one line is labelled as the Stick.
2. `python3 hardware/m5sticks3/tools/stick.py flash`: prints the "Sketch uses ... (53%)" line and the upload log, and
   exits 0. An upload keeps NVS: Wi-Fi, the MC address, the last good MC and the station role survive. A Stick still on
   factory firmware (likely the 3 that have never joined MC): hold the small side button while you plug in USB, then
   replug without it (the `m5stick-bench` skill).
3. `python3 hardware/m5sticks3/tools/stick.py status`: `LINK state=LOOKING FOR MC` or better. If Wi-Fi was lost, or
   the Stick has never joined, Tony sets Wi-Fi himself by typing
   `! python3 hardware/m5sticks3/tools/stick.py cmd 5 "WIFI <ssid> <pass>"` in his own prompt (the quotes keep it one
   serial line), then checks again. The Wi-Fi password never passes through an agent: an agent never sends this command.
4. Unplug it, and repeat for the next Stick (6 in all).

Post-flash check, with MC on the field LAN and all 6 Sticks powered:

- a. Each Stick joins with no typed address: `stick.py status` shows `LINK state=LINKED` (NOT ARMED until it is
  assigned), and the console's ITEMS panel lists it.
- b. In ITEMS, each Stick's firmware reads `h8-0.4+<sha>`. An amber STICK FIRMWARE TOO OLD line means that Stick missed
  the reflash.
- c. The new scope: assign one Stick as CONTROL in a KOTH game. A phone on the new APK, in the circle after START, is
  counted (the hill's console row shows the count, and capture progresses). A phone on 0.4.33 or older is never
  counted, and the hill's row shows the amber old-app line for it. P6 (hill off) is the negative control.

## NEXT GAME: swap and reload, the torture sheet (F650, F645)

Tony, 2026-11-01: swap and reload are P0 core gameplay. Build: an APK and MC from current main (the F650 and F645 fix
branches are merged). One gun with a two-weapon kit (a primary
and a pistol secondary) for every step unless the step names others. Before you start and after every step, read the phone
log: a line `gun was on slot N: the HUD showed slot M` is a desync. The pass rule for the whole sheet is zero desync lines.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| SR1 | 5 | **PASS 2026-11-08.** ALT spam | Control: one ALT, then fire: the round comes from the other slot and the HUD showed it before the shot. Then 10 ALTs at about 2 a second, then fire. Pass: the slot that fires is the one the HUD shows (an even count is the start slot); no desync line. Repeat at about 4 a second. |
| SR2 | 5 | **PASS 2026-11-08.** ALT before the first pull of a life (F650) | Control: a timed respawn, one trigger pull, ALT, fire: the other slot. Then a respawn and ALT with no pull first, then fire. Pass: SWITCHING shows at the press, and the round comes from the slot the HUD shows. If the round comes from the old slot, the gun refuses that ALT: note it (the HUD corrects with GUN WAS ON) and tell brx4. |
| SR3 | 5 | **PASS 2026-11-08.** swap mid-reload | Fire 5 from the primary, pull the lever, ALT during the reload. Control: the same without the ALT, where the reload fills. Pass: the gun ignores the ALT mid-reload (bench 2026-10-02), the HUD stays on the primary, the reload fills, and the next ALT swaps. |
| SR4 | 3 | **PASS 2026-11-08.** reload on a full magazine | Control: fire one round, lever: the reload fills. Then a full magazine, lever. Pass: no RELOADING card, no sound, counts unchanged. |
| SR5 | 10 | **Parts 1-2 PASS 2026-11-08 (0.4.38); part 3 (slot B empty) PASS 2026-11-22 (0.4.46).** the lever after a swap, each pair (F650) | For primary to secondary and back: fire from slot A, ALT to slot B (part-used), lever. Pass: RELOADING on slot B, a reload sound at the press and at the end, slot B full after its reload time, slot B reserve lower by exactly the rounds added, and slot A's count right on the next ALT (the gun may refill slot A too). Repeat with slot A full, and with slot B empty. Control: fire one round from slot B first, then lever: the gun's own reload. The Shotgun as slot B is SR16. |
| SR6 | 5 | **PASS 2026-11-15 (0.4.43).** Easy Reload | A one-weapon kit with Easy Reload on. Pass: ALT reloads (fn 97), the card fills, and no swap shows. Control: the same kit with Easy Reload off, where ALT does nothing. |
| SR7 | 8 | **PASS 2026-11-15 (0.4.43).** the Charge Rifle lock (F226) | Charge from 4 rounds. Pass: the phone reloads the cell at once, the next charge fires, no OVERHEAT word. Control: a full cell, where a charge fires normally. Then swap to the secondary and back, lever: as SR5. |
| SR8 | 8 | **PASS 2026-11-15 (0.4.44; the HUD failed on 0.4.43).** the Energy Rifle heat lock (F229) | Fire to the heat lock (about 75 rounds). Pass: OVERHEAT shows, the lever during the lock does not show a dead RELOADING card, the gun fires again when the heat falls. Control: 20 rounds, no lock. |
| SR11 | 5 | **PASS 2026-11-08.** the lever after an app restart mid-life (F650 review) | A restart forgets which slot fired last. Fire 5 from slot 0, ALT to slot 1, fire 3, then restart the app and let it relink. Lever on slot 1. Pass: slot 1 ends full once, its reserve falls by exactly 3, slot 0 keeps its count, and no desync line. Control: the same with no restart. Note whether the gun's own lever also moved slot 1 (it fired last, so it should). |
| SR12 | 3 | **PASS 2026-11-08.** ALT during the phone's reload (F650 review) | SR5's setup with slot A full: lever on slot B, then ALT within half a second. Pass: the swap happens at once, no `$AMMO` lands on slot B, and the next shot comes from slot A with no desync line. Control: SR3, where the gun's own reload ignores ALT. |
| SR15 | 6 | **PASS 2026-11-08.** ALT after a lever on a full weapon (review 2026-11-06) | The phone assumes the gun ignores ALT while its lever reloads the slot that fired last, after a lever the phone refused on a FULL weapon in hand (log: `lever on a full slot 1: the gun reloads slot 0`, then `ALT ignored by the gun while it reloads slot 0`). Unproven. A/B/A, three times each: (A) control: fire 3 from slot 0, ALT to slot 1 (full), wait 2 s, ALT, fire: the round comes from slot 0 and the HUD showed it first. (B) fire 3 from slot 0, ALT to slot 1, lever, ALT within half a second, fire: record which slot the round comes from. (A) again. Pass: in (B) the round comes from slot 1, the slot the HUD still shows, with no desync line. If it comes from slot 0, the gun takes that ALT: the HUD corrects on that round with one `gun was on slot 0` line; record it and tell brx5 (the hold in the undo half of ammo.js `noteGunLever` must go). |
| SR16 | 5 | **(B) PASS 2026-11-15 (0.4.43).** The gun's own Shotgun reload is hold-to-chain, so (A) loads one shell a tap; a tap under about 180 ms loads none (F672). the first lever loads an empty Shotgun after an AR shot (Tony 2026-11-07, option a) | Kit: Assault Rifle + Shotgun. Tony: "the shotgun needs to reload shell by shell". The gun's lever goes to the slot that fired last, so the phone loads the Shotgun in hand itself, one `$AMMO` a shell every reload_s (log: `the phone reloads slot 1 itself a shell every 400 ms`). A/B/A, three times each: (A) control: fire the Shotgun empty, then lever: the gun's own chain loads it shell by shell, and the log has no `itself` line. (B) fire the Shotgun empty, ALT to the rifle, fire one rifle round, ALT back to the Shotgun, one lever. (A) again. Pass: in (B) the one lever loads the Shotgun shell by shell to full, the HUD shows RELOADING and the count on the gun equals the HUD after every shell, the next Shotgun shot fires, and there is no desync line. Also in (B): a trigger pull mid-chain stops the loading with the shells already in kept. Record any shell the gun loads twice, or a rifle refill during (B) (the gun's own lever on the rifle is expected and correct). |
| SR9 | 5 | **PASS 2026-11-08.** a `$GSET` re-send on a live gun (F645) | Two guns, MC, an FFA head. Mid-life, RESYNC GUN on gun A. Pass: gun A keeps its pools, both weapons and the trigger, and gun B's next hit on A lands (`$HIR` and `$HP`). Control: the same hit before the resync. |
| SR10 | 10 | **PASS 2026-11-08.** an FFA after try-outs (F645) | Four try-outs on gun A, READY, an FFA match. Pass: at T-3 the phone log shows `friendly-fire setting again (F645)`, and every gun takes hits from every other. Control: an FFA with no try-outs. |
| SR13 | 3 | recoil resets on release (F663, F662). **2026-11-24: the gun half PASS on the emulator (the crisp `$TMP` reads 100 at once) and the phone half on the stage (F663 tests); only the time over BLE is left: three holds, not ten.** | Needs the Assault Rifle with `recoil.reset_on_release: true` (F662's numbers, or a bench catalogue). Hold to heavy (the `$ALCD` accuracy falls in two steps), then release. Pass: the phone log shows one `accuracy crisp` write at the release, and the gun's `$ALCD` reads 100 about 160 ms after the last round (predicted median; record each reading, 3 holds). Then bursts long enough to degrade (8 rounds) with a 300 ms pause: every burst starts at 100. Control: the same holds with the flag off, where 100 returns only after about 600 ms of quiet. |
| SR14 | 5 | **Done 2026-11-08: keep X49 (F647).** the crit sound, by ear (F647) | Tony chose an ear check at this bench. At `$VOL,65`, play `$PLAY,,4,6,X49,,,,*` and `$PLAY,,4,6,H21,,,,*` on one gun, three times each in a random order, without naming them. Tony says which one the player heard on 2026-11-01. Then two guns: gun B fires a Burst Rifle at gun A until the phone log shows a crit hit, and Tony listens at gun A. Control: a normal hit, with no crit bit. Pass: Tony names the clip, then picks one: keep `X49`, choose another crit clip, or empty hitCrit (a crit then sounds like a normal hit). Record the pick on F647. |
| SR17 | 6 | **PASS 2026-11-14/15 ((e) on 0.4.43).** In (b) a held USP-S pull holds the AR bind until the release (Tony: no change). the phone owns the swap: ALT in every trigger state (Tony 2026-11-08, ammo.js `altPressed`) | Kit: Assault Rifle + USP-S. Each case three times, then pull once and read the round's slot on the gun's screen: (a) ALT with the trigger released; (b) ALT with the trigger held; (c) ALT mid-burst on the AR; (d) ALT 100 ms after a dry pull on an empty USP-S; (e) two ALTs about 200 ms apart (lands back where it started). Pass every case: the HUD changes weapon at the press and shows SWITCHING for the target's swap time (AR 850 ms, USP-S 500 ms), the swap sound plays, the next round comes from the weapon the HUD shows, and no `gun fired slot` line is logged. The gun itself never swaps (ALT is on 98, silent). Expected, not a fail (Tony 2026-11-08): in (b) and (c) the trigger still held when the swap ends fires at once, one USP-S round or an AR burst, and the shot count includes those rounds. |
| SR18 | 5 | **PASS 2026-11-14.** the cure and RESYNC bind the slot in hand, never slot 0 (the SR18 cure bug, `_bindRows`) | Kit: Assault Rifle + USP-S. ALT to the USP-S and fire once. Then from the MC console press RESYNC for this player, and pull: pass is a USP-S round and `$BMAP,0,1` in the write log. Then ALT and RESYNC again inside the swap (within 500 ms): pass is `$BMAP,0,98` from the RESYNC, then `$BMAP,0,0` at the swap's end and an AR round. Control: RESYNC on the AR binds `$BMAP,0,0`. |
| SR19 | 6 | **PASS 2026-11-14/15 ((d) on 0.4.43).** the lever under the phone swap (bench lv1-8, ammo.js `leverUndoGain`) | Kit: Assault Rifle + USP-S. (a) Fire the AR 4, ALT to the full USP-S, pull the lever: pass is no reload of the USP-S, the AR stays at 28 (the phone logs `put back 28/…` once the gun's refill lands), and no `gun fired slot` line. (b) Fire the USP-S 3, ALT to the AR, fire the AR 2, ALT back to the USP-S, lever: pass is the USP-S reloaded by the phone with the trigger held through the reload, the AR untouched. (c) Fire the USP-S 3 and lever on it: the gun's own reload, no `$AMMO` write. (d) A one-weapon Easy Reload kit: ALT reloads, the write log shows `$BMAP,1,97`, never 98. Captures for brx2 (F668): a Shotgun chain under the undo (does an `$AMMO` write end the chain?), and the AR fired dry, ALT to an empty USP-S, no pull, lever (which slot refills?). |
| SR20 | 5 | **PASS 2026-11-14.** a pull during the swap's `$BMAP,0,98` hold alone delays nothing (the emulator: swp1's refusal came from the AR fire before it, SR21) | Kit: Assault Rifle + USP-S, both loaded, on the phone-owned swap. ALT, and tap the trigger once inside the swap (it fires nothing); release, then pull again at about 150, 300, 450 and 600 ms after the release (one case each, three times). Record which pulls fire and log the write times. Control: the same with no tap inside the swap; the first pull after the bind fires. Do not fire the AR in the 1 s before the swap. Pass: every pull after the bind fires (swp1 showed refused at 117 ms after the release, fired at 300, after AR fire), and no `gun fired slot` line is logged. If a block appears and reaches about 1.5 s, three pulls in a row can trip the phone's stale-pool check (brx5): report it to brx5. |
| SR21 | 5 | **PASS 2026-11-14** (the bench edge is about release + 740 to 780 ms). after a pull that fired one slot, a bind to another slot fires nothing until that pull's release plus the old slot's tok15 (the emulator, F668; review L3) | Kit: Assault Rifle (tok15 850) + USP-S (tok15 500), both loaded, on the phone-owned swap. Tap the AR once, ALT at once, then pull the USP-S at about 300, 600, 800 and 1000 ms after the AR release (one case each, three times). Then the same from the USP-S to the AR, at 300, 450, 600 and 800 ms. Control (L3): ALT with no fire in the 2 s before it, and pull at about 100 ms after ALT: it fires. Pass: AR to USP-S fires from about 850 ms after the release, USP-S to AR from about 500 ms, the control fires on the first pull, and no `gun fired slot` line is logged. Held case (brx5): hold the trigger through an AR burst and an ALT, keep holding about 1 s, release, then pull the USP-S at once. Record the first round's time from the release and from the ALT. The model says the release ends live fire, so the round comes at about release + 850 ms; if it comes at about ALT + 850 ms, the swap hold ends live fire and the HUD swap timer (`_gunSwapReadyAt`, counted from the release) can start earlier: report it to brx5. Also report any `swap timer: a held pull hit the 5 s cap` line in the phone log (a release the link lost). |
| SR22 | 5 | **Not run; needs a Stick powerup.** a double ALT after a heavy fires the heavy: a `$WEAP` moves what the trigger fires once the bound slot has fired, and re-sent binds do not undo it (the emulator, F668; brx5's guard) | A/B/A: 0.4.40 without the guard, the guard build (brx5-weapguard), then 0.4.40 again. Kit: AR + USP-S. ALT to the USP-S and fire one round (the HUD shows 11). Take the Rockets at the station and fire one rocket. ALT (the HUD goes to the AR), wait about 1 s without a pull, ALT again (the HUD goes to the USP-S), wait about 1 s, and pull once. Variant: hold the trigger through each swap's SWITCHING; expect no round until the bind, then a USP-S round. Pass on the guard build: a USP-S round (11 to 10, rockets unchanged), and in a life with no heavy the swap log shows no re-equip line. Without the guard (the emulator's prediction): a rocket fires or the pull is dry, with the HUD on the USP-S, and the log shows `gun fired slot 2, bound 1`. |
| SR23 | 5 | **Hold case PASS 2026-11-15 (first round 1.68 s after the `$SPAWN` write); the tap cases PASS 2026-11-22 (the phone's weapon delay, about 1.75 s, gates them). "The early ALT does not swap" below is stale: the phone-owned swap keeps an early ALT and binds it when the delay ends.** after `$SPAWN` the trigger and ALT do nothing for about 1.5 to 1.6 s, and each `$SPAWN` restarts it (the emulator, F668; no capture has a pull this soon after a spawn) | Kit: AR + USP-S, both loaded. Die and respawn, then pull the trigger once at about 0.5, 1.0, 1.4 and 1.8 s after the respawn sound (one case each, three times). Then respawn and hold the trigger from about 0.5 s: record when the first round fires. Repeat the hold with the USP-S in hand. Then respawn, ALT at about 0.6 s, and pull at 2.5 s. Log the `$SPAWN` write times. Pass: the pulls before about 1.5 s fire nothing, the held trigger fires at about 1.5 to 1.6 s (AR about 1.6, USP-S about 1.5), the early ALT does not swap, and no `gun fired slot` line is logged. If the phone shows a weapon-ready cue earlier than the gun fires, report it to brx5. |
| SR24 | 15 | **New 2026-11-29 (brx-desk-swap), top priority.** ALT while the gun's own lever reload runs. The 2026-11-29 bench (0.4.47) lost the trigger 3 of 3 times: the phone bound slot 1 during the gun's reload of slot 0, a pull before the refill took that bind, and the gun then fired slot 0 on every pull. The fix holds the bind (`$BMAP,0,98`) until the gun's refill. Kit: Energy Rifle + USP-S, then Assault Rifle + USP-S; an APK from a main that holds the fix. | Per kit, A/B/A. **A (control):** fire 5 from slot 0, pull the lever, wait for the refill, fire once (slot 0, full magazine less one), ALT, fire (the USP-S). **B:** fire 5 from slot 0, pull the lever, ALT about 1 s later, then pull the trigger about 5 times a second until the USP-S fires. Pass: the HUD shows the USP-S and SWITCHING at the ALT; the pulls fire nothing until the refill; the log shows `the bind of slot 1 waits for the gun's own reload of slot 0`, then `the gun's reload ended (slot 0 refilled); bind slot 1`; the next round is the USP-S; an ALT back shows slot 0 full; no `gun fired slot` or `gun was on slot` line. **A** again. Then, on the Energy Rifle kit only (the phone reload path): fire 3 from the USP-S, ALT, fire 3 from the Energy Rifle, ALT to the USP-S, pull the lever, then pull the trigger from about 2 s on. Same pass. Last, an open question for the desk (review r2): fire the Energy Rifle about 10 rounds (warm, not locked), ALT to the USP-S, pull the lever, and read whether the gun refills a slot or only vents the heat; the phone holds the trigger up to about 4.5 s in the vent case. If a `gun fired slot 0, bound 1` line shows anyway, the second one must be followed by `re-bind ... (re-equip)` and USP-S rounds: note it, it is the cure, and the fix missed a path. | [F650](FOLLOWUPS.md), [F277](FOLLOWUPS.md); log 2026-11-29 |

## NEXT: the hill tally relay (A88)

Contracts A88, `utility.md` §5d.8 item 10. A following hill advertises its Domination tally (`own_ms` in whole seconds) as
manufacturer data beside its UUID. An ended phone advertises how long ago it ended in byte 11, in 4 s steps. A hill that
hears it ends the game, gives back the time it banked after the end and marks the tally final. The phone relays the
tally to MC as a `hill_tally` fact on the way back. About 70 minutes: one Stick hill reflashed from main (P1), two player
phones on the APK from main (P3), a third phone on an APK from before A88 (0.4.36 or older) for HT3, one gun on each new
phone, MC from main, and the laptop scan `python hardware/m5sticks3/tools/blescan.py 600` on Windows Python, which prints
a `tally` line (game, final, own seconds per tid) each time the hill's tally changes. Domination, one hill, red against
blue. Note the console clock at each capture and at END. `$VOL,65`.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| HT1 | 10 | the 31-byte advert carries the tally and still decodes as a station | A: the hill armed but not following (no live phone yet): the scan prints its OBRX UUID and no `tally` line, and the phone HUD's hill row shows the hill. B: start the game; a red phone on the point. The scan prints `tally game=<this game> final=False` with red's seconds climbing about 5 at a time, and the HUD hill row still shows the hill. A again: the operator point RESET on the Stick (follow mode ends): the `tally` lines stop, and the HUD still sees the hill. Pass: the tally appears only while following, and the HUD never loses the hill. |
| HT2 | 20 | an ended phone finalises the hill, trimmed to the end within ±2 s | A (control): red captures, stays on the point, and the host ENDs at about 60 s after the capture. The scan prints `final=True` within a few seconds of END, with red's seconds equal to END minus the capture time ±2 s, and they stop climbing. B: a new game; red captures and walks out of the hill's Bluetooth range (beyond about 30 m, or behind two walls) but stays on Wi-Fi. The scan keeps printing `final=False` with seconds climbing past END. Wait 60 s after END, then red walks back to the hill. Within about 5 s of arriving the scan prints `final=True`, and red's seconds drop to END minus capture ±2 s, then stay fixed for 60 s. A again. Pass: B's final matches A's arithmetic within ±2 s, and no final appears before red is back. |
| HT3 | 15 | an old APK cannot finalise a hill | B': HT2's B with the old-APK phone as red (it sends no end info). After it walks back the scan still prints `final=False` and the seconds keep climbing. Control: then the new-APK blue phone, ended in the same game, walks to the hill: `final=True` with the seconds trimmed to END minus capture ±2 s. Pass: only the new APK finalises. |
| HT4 | 5 | the PASS THE HILLS line | During HT2's B, on red's results screen: PASS THE HILLS ON THE WAY BACK shows in the footer under the sync line. Control: a TDM with no hills on the same phone: no such line. Pass: the line shows only after a game with hills, and only on an APK from main with MC's `hill_tally` on (brx4's half). |
| HT5 | 20 | MC scores from the relayed tally when no phone's report has the capture | A (control): both phones in Wi-Fi throughout. The console scores the hill from the phones' `own_change` reports, with no SCORED FROM HILL TALLY line. B: blue stays out of the hill's Bluetooth range until END, so no phone in Wi-Fi hears the capture. Red captures with its Wi-Fi off (aeroplane mode with Bluetooth back on), and the host ENDs. Switch red's phone off, and keep it off until this step is checked, so its queued reports never arrive. Blue, an ended phone in Wi-Fi, walks past the hill. The hill's console row reads SCORED FROM HILL TALLY, then NO PHONE REPORTED IT (no phone reported this hill at all) or PHONES SAID ... (a phone reported the hill but missed the capture, as when blue re-asserted it neutral before walking away), and red's points equal the hill's final `tally` line from the scan exactly: MC takes the tally as it is. C (second control, brx4): B with red's phone left on. It walks past the hill and back into Wi-Fi, so its queued `own_change` reports arrive with its relayed tally. The timeline is complete, so there is no SCORED FROM HILL TALLY line, and red's points are END minus capture ±2 s. Pass: the line shows only in B, and B's score matches the scan's final tally. |

Send HT1-HT5 to brx5 (the phone and the Stick half) and brx4 (the MC half). A fail in HT2 or HT3 is a hill-side bug
(`control.js`, `presence.h`); a fail in HT5 with a correct `final=True` line is an MC or relay bug.

## NEXT: the hit effect of accuracy (F662)

The balance sims assume that accuracy X lands X % of rounds. Only one direct reading exists: `$TMP` t4 at 50 gave 7 hits
of 17 (2026-09-18, the `$ALCD` row of `protocol/brx-protocol.md`). The 2026-09-09 words do not measure it, because they
came from the gun's own walk down to its floor. The game on 2026-11-01 felt as if a held AR beats a bursting one, which the
sims do not predict. This sheet measures the map.

The gun shoots and the IR rig RECEIVES: the gun's firmware applies accuracy when it fires, so the rig cannot play the
shooter. Arm one gun with the Assault Rifle from `compile.resolve()`. No phone on the gun: a linked engine re-writes t4
under recoil. Set accuracy the way a game does, with the `$TMP` t4 offset (all 12 commas), sent after any `$SPAWN`
(`$SPAWN` clears it): 0, -30, -55 and -80 give 100, 70, 45 and 20. `$ALCD` streams only on a round, so read token 2 from the
first round of each cell and record it. Capture with `native_capture.py`, one label per cell. Count, for each cell: rounds
fired (the `$ALCD` count), words received, words at magnitude 0, words with damage, and stitched words whose candidates
disagree on magnitude 0 (count those as unresolved, not as hits or misses). The hit fraction is words with damage over
rounds fired. `$VOL,65`. About 85 minutes, plus the 25 m set-up.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| HE1 | 10 | the receiver sees every round at 10 m | Control for the sheet: no `$TMP`, accuracy 100. 50 rounds held, then 50 single shots about 1 s apart, receiver 10 m from the muzzle. Pass: at least 48 of 50 words received each way, none at magnitude 0. Fewer means a reception problem: fix the line of sight before HE2. |
| HE2 | 10 | one cut, A/B/A | 50 single shots at 100, then 50 at 45 (`$TMP` t4 -55), then 50 at 100 again (t4 0). Pass: both 100 runs match HE1 within 2 words, so nothing carried over. Record the 45 hit fraction. |
| HE3 | 25 | the grid at 10 m | Accuracy 70, 45 and 20, each 50 held and 50 single (300 rounds). Restore t4 0 and fire 10 at 100 between cells. Pass: each restore run has no magnitude-0 word. Record every cell. |
| HE4 | 25 | the grid at 25 m (outdoors, shade) | HE1's control at 25 m first: its received count is the reception baseline at that range. Then HE3's six cells. Divide each hit fraction by the 25 m baseline, so lost words do not count as misses. |
| HE5 | 15 | the rig proxy matches a real victim | A second gun as the victim, headset 10 m away, on the Standard pool (115). Respawn it after every 10 shots, so it never goes down (10 hits are 80 damage). 50 single shots at 100, 50 at 45, 50 at 100. Count `$HIR` with damage on the victim. Pass: the 45 fraction agrees with HE2's within 15 points. |

Record the effect per cell: (1 - hit fraction at X / hit fraction at 100) / ((100 - X) / 100). 1.0 means the sims are
right; lower means the sims overstate recoil. Send the table to brx3: it refits the sims' recoil rules and decides F662.

## NEXT: the Energy Shotgun frame (F661)

The Energy Shotgun row is in the catalogue but hidden (2026-11-02). Build each frame from `compile.resolve()`'s Shotgun frame and change only the
tokens the step names; the full test frame is close to `resolve("energy_shotgun")`, which ships t38 = 1 until ES0 picks. Never start from a capture. After every `$WEAP`, send `$AMMO` so the gun holds the cell the frame
names (F207). Heat streams in `$ALCD` token 5, one frame a round: a gun at rest sends nothing. `$VOL,65`. About 85
minutes, one gun and its headset, the rig receiver, and a second gun for ES5.

⚠ **t38 has a second meaning on this frame.** The Shotgun is a two-word weapon (t1 = 2). On such a weapon the firmware
also reads t38 as the headset word's repeat count, `max(1, t38)`, at 200 ms or more apart (the t37/t38 and t12/t13/t42
rows of `protocol/brx-protocol.md`). That pairing is untested. t38 = 150 might send about 150 headset words a pull, which is
F638 at its worst. ES0 settles it before any heat step.

The cell tokens: the resolved Shotgun starts its clip at 6 (t39) and leaves 24 behind (t40). Every ES frame sets t16 = 24,
t39 = 24, t17 = 48 and t40 = 24, so no reload lands before a lockout. The **full test frame** is the resolved Shotgun with
those four, plus t14 = 450, t18 = 1400, t19 = 0, t24 = 13, t35 = `D11` and the t38 value ES0 picks.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| ES0 | 15 | what t38 does to the headset word | The rig receiver 1 m from the shooter's headset, out of the barrel's line. Count only headset words (magnitude 20, the t12 value): a barrel word (19) can reach the rig by reflection. Control: the resolved Shotgun with the four cell tokens: 3 pulls, 5 s apart: one headset word a pull. B: add t38 = 150: ONE pull, then wait 40 s and count. C: t38 = 1 instead: 3 pulls. Restore the control and fire 3 pulls. Pick the frame for ES1: t38 = 150 if it gives one word a pull (F229 proved 150 turns overheat on); otherwise t38 = 1 if it gives one word; otherwise the barrel-only frame (t1 = 0, t5 = 39, no headset word) with t38 = 150. Note: barrel-only puts all 39 in the gun word at the 30 % outdoor reach, so the F661 balance rows need a re-run if it is used. |
| ES1 | 15 | a single-shot frame can overheat | Control: the resolved Shotgun with the cell tokens, 20 pulls about 450 ms apart: token 5 stays 0, no lockout. B: the same with ES0's t38 only (t24 is 0): token 5 still 0. C: add t24 = 13: token 5 climbs. A: the control again: 0. Pass: C locks the gun out (the trigger stops firing, the `D11` cue plays) with no reload before it. Record token 5 after every pull and the pull that locks. Predicted: pull 8 (13 a pull, lockout near 99). If ES0 chose t38 = 1 and token 5 does not climb in C, t38 = 1 may not enable overheat: run B and C again on the barrel-only frame with t38 = 150 before calling a fail. |
| ES2 | 20 | how t24 maps to heat, and whether heat falls | ES1's C frame. Pulls 450 ms apart, then 1 s apart, then 2 s apart: record token 5 after each pull. Then rest 10 s and fire one pull: its token 5 minus one pull's heat is the heat left after the rest. Then t24 = 6 and t24 = 26 at 450 ms. Pass: a table of heat a pull against t24 and pull spacing. Equal heat a pull at every spacing, and none lost at rest, means no cooling: build the lever row (F661 A2). Heat lost between pulls or at rest means the self-cooling row (D) is possible. Compare with the Energy Rifle: t24 = 6 climbed about 3 a shot (F229). |
| ES3 | 15 | the lever vents the lock and refills the cell | The full test frame. Fire to the lockout. Then one lever pull: record whether the gun fires, and token 5 on the next round. Repeat pulls until it fires. Then a held lever. Pass: the lockout clears with the lever, the `$ALCD` count refills to 24 from the reserve, and the first round after the lever comes about 1.4 s (t18) later. Control: the lever on a part-used cell with no lockout refills it with no heat change. Note any reload sound at each press. |
| ES4 | 15 | no headset word trails the release (F638) | Shooter: the full test frame; victim gun B, headset 3 m away; the rig receiver beside B's headset is the counter (8 blasts can take B down, and no pool holds 312). F638's step 101 method: 8 blasts as fast as the gun allows, release, then watch the rig for 3 s, and B's `$HIR` while B is alive. Respawn B before each run. Pass: no headset word more than 300 ms after the last gun word. Control A: the resolved Shotgun (400 ms) shows no tail either. Control B: the resolved SMG frame (100 ms) DOES show a tail, which proves the method can see a backlog. Order: Shotgun, test frame, Shotgun, then the SMG. |
| ES5 | 5 | the sounds (ears) | Play each candidate on the full test frame: fire `H111`, `H103`, `SW36`, `E13`; overheat `D11`, `X19`; vent `X45`, `X44`, `H110`; cell ready `U14`. Tony picks one a slot. Silence control: the same frame with the fire sound slot empty, and ask again. |

Send ES0-ES5 to brx3. If ES1 fails on every frame ES0 allows, or ES3 fails, there is no Energy Shotgun on this gun, and
F661 goes back to Tony.

## NEXT: the melee swing and the night range cut (F649, F580)

Tony, 2026-11-02: melee hits for 60, one swing every 3 s day and night (`$WEAP` t14 3000 on slot 4), and at night every
weapon's range tokens (t2, t13, t42) compile at 0.75 of the day value. Arm from `compile.resolve()`: the day frame with
`night=False`, the night frame with `night=True`. Never start from a capture. `$VOL,65`. About 45 minutes, two guns
and their headsets, outdoors in the dark for MN2 and MN3. Record each swing's `$HIR` on the victim.

⚠ t2 is a carrier-frequency token, not a proven reach limit (the range-token note, F580). From about 31 upward the
hit curve is flat, so 0.75 of a value at 55 or more (41 or more) should change nothing. The Shotgun's 30 drops to 23, inside
the 13-26 transition band, where hits fall off steeply. Melee's outdoor 60 drops to 45, on the flat part.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| MN1 | 10 | **PASS 2026-11-08, partial (the 1 s and 2.8 s pairs and the t14 A/B/A not run); Tony keeps N92.** the gun blocks a second swing inside 3 s | Victim headset at 0.5 m. Control: one swing, then a second swing 4 s later: two `$HIR` at 60. B: a swing, then a second swing 1 s later, then 2 s, then 2.8 s (a fresh first swing before each): no `$HIR` from any second swing. A: the 4 s pair again: two hits. Then A/B/A on t14: 1000, 3000, 1000, with the 1 s pair: it hits at 1000 only. Pass: no second hit inside 3 s at t14 3000, and the 4 s control hits. Also record, for each refused second swing, whether the gun still sends `$ALCD,…,4,…` (F665: the answer decides whether the HUD's "melee ready" icon can stay dim longer than the gun blocks). The icon must not show ready during the blocked window. |
| MN2 | 25 | the night cut shortens melee reach (the F580 check) | Control: a cloth over the victim headset at 1 m gives 0 hits. Day frame, five swings at 2, 4, 6 and 8 m (3 s apart). Night frame, the same. Day frame again, the same. Pass: the night run's longest distance that hits is shorter than both day runs, and the two day runs agree within one step. Equal reach day and night means the cut does nothing for melee: F649's night half goes back to Tony. |
| MN3 | 10 | the night cut on the Shotgun gun word | The Shotgun at 10 and 20 m, ten pulls a cell, day, night, day. Read the gun word (19) and the headset word (20) apart. Pass: record the hits per cell. Predicted: the gun word falls at night (t2 23), and the headset word does not move (t13 75, on the flat part). |

Send MN1-MN3 to brx3. If MN2 and MN3 show no change, the night cut has no effect on this gun, and Tony decides again.

## Sunday AM: the bench before the game on 2026-11-01

Tony benches in the morning and wants to play a game in the afternoon. This sheet puts gameplay first and the Stick
last. It re-orders NEXT ([below](#next-the-bench-after-0430-2026-10-26)) and cites its steps; the procedures stay
where NEXT points. Tier 0 and Tier 1 together take about 3 h. Every phone runs 0.4.30 (`cfba95df4`, which holds
`9aaa8e18e`, `7cd0c8f6`, `d411db236`, `ea855883` and `7890c7e4`), and MC runs from current main.

### Pre-flight, before Tony arrives (about 30 min)

| # | step | who |
|---|---|---|
| P1 | Fast-forward the main checkout to `origin/main` (`git merge --ff-only`). The Windows venv runs that checkout, so steps 3 and 33 need it. First check that no session has uncommitted work there. | an agent, on Tony's go |
| P2 | Check the APK: `sha256sum` of `brx-companion-0.4.30-android-release.apk` (from the local 0.4.30 release worktree, `webapp/download/`) reads `2ac7e64e…`, as its build.json says. | an agent |
| P3 | Install that APK on both player Pixels and on the grey Pixel (the hill). Open the app once; its build reads 0.4.30. | Tony, or an agent over wireless adb if Tony says so |
| P4 | Start MC from the main checkout, detached, with `node scripts/mc.mjs --bench-volume 65` (through npm it is `npm run mc -- --bench-volume 65`: npm takes the first `--` itself). Check that the banner shows the main sha and the BENCH VOLUME line. | an agent |
| P5 | Charge every gun, headset and phone. Pick two guns and their headsets (Tactix-FE30 and Tactix-9498, as Group E pins them). | Tony |
| P6 | `$VOL,65` on every gun for the laptop MCP steps (the bench-session skill). | an agent |

### Tier 0: go or no-go for the afternoon (about 85 min)

Both guns, both player phones, MC, and the grey Pixel as the hill. Run in this order.

| step | minutes | what it proves | control and pass |
|---|---|---|---|
| AM1 | 5 | the build | Each phone's build.json `git` reads `cfba95df4`. Before any result counts, run the build gate below (`git merge-base --is-ancestor`). |
| AM2 | 10 | phone-to-gun connect | Control: phone 1 links its gun. A/B/A: phone 1, phone 2, phone 1, then the 5 re-picks of 0422 C.28 on each phone. Pass: each link within 20 s, with no loop and no "No guns found". Fail: log the time and the phone log. |
| AM3 | 15 | the catalogue on the guns | NEXT step 19 (the SMG through MC, 5 min), then NEXT step 37 (the AR, Shotgun and USP on the gun, 10 min). Pass: as those steps write them. A weapon that fails comes out of the afternoon kits. It does not stop the game. |
| AM4 | 20 | TDM, start to result | A 5 min TDM match from a preset (MC arm, START). Control: the first kill of the match scores on both HUDs and on the MC board. Then each player: 3 kills, a timed respawn after each, and 5 ALT swaps with a shot after each. Pass: every kill scores once, the down player stays down until the respawn (no HUD cards, F296's down loop on the headset), each respawn fires, no life starts at 0/0 (F533), and no swap leaves the HUD on a weapon that does not fire (F542). At the whistle: RESULT PENDING, then the result on both phones and the debrief on MC. |
| AM5 | 20 | KOTH and the hill | A KOTH match with the grey Pixel as the hill, 5 min, every phone on the hill (this also gives NEXT step 52's F342 numbers: read them from this match). Control: one player alone captures and the hill banks HELD time. Then a contest, then the owner killed on the hill (1017 L4: no banking while down). Pass: capture, contest and bank as L4 writes them; at the whistle the console shows WAITING FOR CONTROL POINT 1 until the hill reports, and the result counts the hill. |
| AM6 | 10 | FFA and the result wait (A83) | A 3 min FFA match. At the whistle, put phone 2 in airplane mode. Pass: the console names phone 2 with FINAL IN, phone 1 shows RESULT PENDING, and at 2 min the console shows FINAL AFTER 2 MIN WITHOUT. Airplane mode off: phone 2 gets the current result, never PROVISIONAL (the F630 and F633 fixes). Then in the debrief, rename one player and move one to the other team: no result changes or clears (the F631, F632 and F634 fixes). |
| AM7 | 5 | outdoor play volume | Stop MC (no match ARMED or LIVE), restart it with plain `npm run mc`, and check that the BENCH VOLUME line is gone. Arm one gun for an outdoor match: its head sends `$VOL,90`. Outdoors at about 10 m, Tony hears the shot and the kill sounds. Control: the same gun on the bench MC at 65. Then restart MC with `--bench-volume 65` for Tier 1. |

**GO / NO-GO for the afternoon.** GO for TDM and FFA when AM2, AM4 and AM7 pass. GO for KOTH when AM5 passes too.
NO-GO for every mode when a phone cannot link its gun (AM2), or a match will not arm or start, or kills do not score
(AM4). A failed AM5 removes KOTH only: play TDM or FFA. A failed AM6 does not stop the game: the host reads the MC
board and presses FINALISE. A weapon that fails AM3 comes out of the kits. Inaudible play at 90 (AM7) needs Tony's
call before any game.

**Results, 2026-11-01 (0.4.30, brx1 recording):** GO; the afternoon game ran.

| step | result |
|---|---|
| AM1 | pass |
| AM2 | pass: about 1 s to link, first try on both phones |
| AM3 | SMG disabled for the day (F638, its headset emitter backlog); the USP swap diverged twice in about 10 swaps (F542) |
| AM4 | pass: 9 kills and 9 deaths, each booked once, result not provisional |
| AM5 | pass: capture, contest, no banking while the owner was down; hill red 80 s, blue 51 s. The hill radius stayed at the default -78 dBm (Tony: "a good level") |
| AM6 | partial: the result reached the phone in 26 s over the mobile backhaul, so the 2 min wait never ran. Run again with mobile data off too |
| AM7 | pass: 90 is audible outdoors |

New rows from the morning: F636 (`no_config` after any push but the first), F637 (a second `$START` on a started gun),
F638 (the SMG backlog) and F639 (a game piece pick resets the loadout exclusions). MC now ends an open try-out
before a push (`928e7e45c`).

**Results, 2026-11-01 afternoon (0.4.31 and 0.4.32, MC from main, brx1 recording):**

| step | result |
|---|---|
| AM6 again (Wi-Fi and data off at the whistle) | pass: at 2 min 03 s the result released final with the Pixel 10 Pro listed as awaited, MC kept retrying, and with data back on the phone synced and showed FINAL |
| F636 | confirmed fixed: a try-out then a push acked ok on both guns, and so did later pushes |
| NEXT 20 (F533) | partial: 1 of 5 relink runs, healed |
| NEXT 21 (F532) | pass |
| NEXT 22 (F530) | pass, 6 of 6 |
| NEXT 3 (F226, F575) | done: the lock delays the reload; the gun cools while it fires |
| NEXT 7 (B26) | not run as written; F641 is new |
| NEXT 37 | AR and Shotgun done; the USP is left |
| NEXT 101 (F638) | partial and confounded |
| NEXT 102 (Energy Rifle heat) | done: 76 rounds to the lock on both guns |
| F542 | a new model: after ALT the lever reloads the slot fired last, until a shot on the new weapon |

### Tier 1: gameplay rows by value per minute (about 95 min)

Each step is the NEXT step it names, run as NEXT writes it. Steps 3 and 7 move to the laptop MCP (Group A's rig);
step 18 needs the IR rig boards.

| order | NEXT step | minutes | why it is here |
|---|---|---|---|
| 1 | 20 (F533, F416, F541's tap) | 20 | a lost spawn write at go-live starts a player with no ammo |
| 2 | 22 (F530) | 15 | the host's FORCE RESPAWN in a real game |
| 3 | 21 (F532) | 10 | a gun power-cycled mid-match must not book a death |
| 4 | 3 (F226 and the F575 heat read) | 25 | the heat table is F575's input to Tony; a lock below one charge takes the Charge Rifle out of the kits |
| 5 | 18 (F264) | 15 | how a dead gun leaves its dead state; RESYNC GUN depends on it |
| 6 | 52 (F342) | 5 | read only: the numbers come from AM5's match; 5 min is the log read |
| 7 | 7 (B26) | 5 | local play with no headset; not an MC game blocker |

**Past 3 h, in this order:** step 23 (F542, 45 min), step 33 (F618, 30 min), then NEXT in its own order. Step 33 does
not gate the game: the compiler refuses Armour Piercing on the AMR, the Burst Rifle and the USP until it passes.

### Tier 2: optional

Group G (the Sticks, NEXT steps 63 to 84) and Group H (the field network, steps 85 to 87). Run them only after Tier
1, and only if Tony wants to.

### The afternoon game

- **Mode:** TDM or FFA; KOTH only if AM5 passed (the GO line above).
- **Venue:** outdoors, so play volume is 90. MC runs with no `--bench-volume`: the console header shows no BENCH VOL
  tag.
- **MC:** from the main checkout root, `npm run mc`. Restart it only between matches, never while a match is ARMED or
  LIVE.
- **Phones and guns:** each player's Pixel on 0.4.30 with the gun it linked in AM2; the grey Pixel is the hill for
  KOTH. Use only guns that passed AM2 and AM3. Do not open the Callsign app on any of them.
- **A phone drops mid-match:** the player keeps playing. Reopen the app; the link comes back by itself within about
  20 s, or tap TO RECONNECT. If the gun is dead and the HUD shows alive, the host uses RESYNC GUN, then FORCE
  RESPAWN. After the whistle the result waits for that phone for up to 2 min; the host can press FINALISE sooner.
- **Never push config to a gun after START.** Change kits in the lobby only.

## NEXT: the bench after 0.4.30 (2026-10-26)

Every open bench row in [`FOLLOWUPS.md`](FOLLOWUPS.md) (91 on 2026-10-26, after Q13 and F537 closed) in one ordered
list, plus the unrun fix checks of the 0.4.24 and 0.4.26 sheets. The groups run in
rig order, one-gun groups first, so the rig changes as few times as possible. The Stick group (G) and the network
group (H) need one gun only, but they come after the two-gun groups because each replaces the rig: the Sticks on USB
with their own MC set-up, and a field router with no uplink. Each step gives its minutes, its control, its A/B/A, the
result that closes the row, and the result that reopens it. A step marked "read only" is a measurement with no A/B/A,
and says why. The procedure stays in the sheet each step cites. Short names: 0422, 0424, 0426 and 1017 are
[`bench-rebench-0422.md`](bench-rebench-0422.md), [`bench-rebench-0424.md`](bench-rebench-0424.md),
[`bench-0426.md`](bench-0426.md) and [`bench-field-1017.md`](bench-field-1017.md); runbook is
[`bench-2026-09-24.md`](bench-2026-09-24.md); levers and screamers are in the Equipment key. Runnable total: about 24
h 25 min (steps 1 to 95, 101 to 106; steps 4, 5, 6, 9 and 20 left the bench on 2026-11-24), so it takes several sittings. The optional fix checks (35 min) and the blocked steps (30
min) are not in it.

**Build gate: run on the newest APK, and check the fix each step tests.** The newest APK is 0.4.30, built locally
on 2026-10-28 from `cfba95df4` (not published). It holds the balance set of 25 October (`9aaa8e18e`), F532's
down-player reboot check (`7cd0c8f6`), F530's operator-respawn hold until 2.5 s after the death (`d411db236`), and
F542's old-slot round and post-spawn ALT rule (`ea855883`, after the `$LCD`-slot fix `7890c7e4`). Steps 21, 22 and 23
test the last three. Step 33 (F618) runs from the laptop MCP, not a phone: it needs the AP re-key in
`compile.resolve()`, so run the MCP from a checkout at or after `9aaa8e18e` (the Windows venv runs the main checkout's
code). Before a result counts, check the step's commit against the installed APK's build.json `git` with
`git merge-base --is-ancestor`.

**Start here.** The top of this file holds the order (*Start here*, rewritten 2026-11-16). Steps 1, 19, 23, 47 and 72
are closed.

**Before every group.** Install the newest release APK on every phone, and log its `versionName` and the `git` in its
build.json: a step on an older APK is not a result. `$VOL,65` on every gun, and MC with `--bench-volume 65` (the
bench-session skill). Arm every gun from `compile.resolve()`, the MC push or the CLI's compiled head, never from a
capture. End every step re-armed, or power-cycle the gun: never end on a bare `$CLEAR` (F11). Do not hold the trigger
while a gun powers on (F545), except in step 28. Guns, as the source sheets pin them: Tactix-9498 is the player gun
(0426, 1017, 0422 Sitting A), Tactix-E20D is 0426's second gun and outdoor target, and Tactix-FE30 is player 1 in 0422
Sitting C. Tactix-XXXX marks a gun no sheet pins.

### Group A: one gun alone on the laptop MCP (1 gun, no phone, about 200 min)

Tactix-9498 and its headset. Force-stop any phone app that holds the gun. Arm from the 0422 Sitting A recipe.

1. F548: closed 2026-11-16 as superseded (the SMG is hidden; the Energy Shotgun replaces it). Nothing to run.
2. A large reserve counts down (10 min; no open row). Control: the shipped Energy Rifle frame with
   `$AMMO,0,300,384,1,*` echoes 384. A/B/A: shipped, then t17 1200 with t40 600, then t17 2400 with t40 1200, then
   shipped. Closes: each echo reads the reserve sent and falls by the rounds loaded; then raise `RESERVE_PROVEN_MAX`
   in compile.py. Reopens: a 600 echo after `$AMMO` alone means `$AMMO` clamps to t17. (0426 P2.2, 1017 P1.0)
3. **F226** and F575's heat read: done 2026-11-01 (log). The lockout delays the reload, it does not refuse it; the
   heat table is in F575.
4. **Off the bench 2026-11-24: the emulator answered (F668 (h): t14 is a floor between pulls; the row has the numbers).** **F668** rule (h), which holds F562's question: is t14 a floor between pulls? (5 min). Control: the Assault Rifle held fires about 10 rounds a second.
   A/B/A: the AMR held for 10 s, taps at 250 ms, taps at 400 ms, held again. Closes: no two rounds closer than t14
   (the emulator: 250 ms taps fire every second tap, 2.0 a second, and 400 ms taps 1.25 a second). Reopens: two rounds
   closer than t14, so the player-paced TTK (Balance rules row 14) goes back to brx2. (1017
   P3.2)
5. **Off the bench 2026-11-24: the emulator answered (the reload keeps a slot change; F277 has the numbers).** **F277**, a slot change during a reload (10 min). Control: a reload with no slot change ends with `$ALCD` on its
   own slot. A/B/A: control; start a reload, press ALT before it ends, read `$LCD` and the `$ALCD` slot after it;
   control. The 2026-10-17 bench found the gun ignores ALT during a reload, so log whether the ALT took at all.
   Result: says whether the reload undoes a slot change; the row stays open for step 25 and the detector. (FOLLOWUPS
   F277, code read 2026-10-26)
6. **Off the bench 2026-11-24: the emulator answered (`$AMMO,0` does not move the trigger off slot 2; part 2 closed).** **F592** part 2, `$AMMO,0,...` with a heavy held on slot 2 (5 min). Control: with the heavy equipped after the
   life's first pull (F436), one pull fires slot 2. A/B/A: control; send the recipe's `$AMMO,0,...` row and pull;
   re-equip and pull. Closes part 2: the `$ALCD` slot after the write says whether `$AMMO,0` moves the trigger.
   (FOLLOWUPS F592)
7. **B26**, a gun with no headset in local play (5 min). Control: the same gun with its headset fires. A/B/A: headset
   on, removed, on. Closes: fires or refuses; the answer updates `docs/manual/fix.md` "Won't fire" step 1. (0422 A.19) **→ 2026-11-01:** not run as written (local play). An app game on 0.4.32 showed a headset dropped mid-match does
   not stop the barrel for at least 3 s: that is F641, step 107.
8. **S10**, the L10 hold (5 min, eyes). Control: on a spawned gun with the strip blanked (`$GLED,,,,5,,,*`),
   `$GLED,3,3,9,0,1,,*` paints two dim green segments and a dark third. A/B/A: the paint; each of the four frames of
   0422 A.20 sent one at a time; the paint re-read after each. Closes: it holds 60 s and survives all four. Reopens: a
   frame paints over it. Power-cycle after (F35). (0422 A.20)
9. **Off the bench 2026-11-24: the emulator answered (a held fn 97 ALT drives the chain like the lever; F128 is a desk row now).** **F128**, the Shotgun tap and hold (5 min). The 1017 P1.2 match-3 loadout (the AMR in slot 0, the Shotgun in slot
   1). Control: the AMR, part-empty, refills with one lever pull. A/B/A: AMR; Shotgun emptied with
   `$AMMO,1,0,<reserve>,1,*`, then the lever under 200 ms, 1 s and 3 s, three times each; AMR. Read: shells per pull
   from `$ALCD` (expect 0, about 2 and 6, at about 420 ms a shell), for the HOLD state; the `easy_reload` hold
   question stays open. (1017 P2.2)
10. **F282**, optional research, the muzzle flash tokens (10 min, a dark room). Control: the compiled AR shows its
   normal flash. A/B/A: t25 alone, compiled, t26 alone, compiled; then one try of an empty t27. Result: which token
   removes the flash and what an empty t27 plays; not an MVP gate. (0422 A.21)
11. **Off the bench 2026-11-24: the emulator answered (615 ms from the last round; part 4 closed, F691 for the model).** **F308** part 4, optional: the Burst Rifle's t23 with a fixed-rhythm trigger puller (10 min). Control: the
   Shotgun's interval reads about 720 ms against 700 configured (the gun's 20 ms overhead). A/B/A: Shotgun, Burst
   Rifle, Shotgun. Closes: the gap between bursts reads about 540 ms plus that overhead (hand pulls bound it at 540 to
   615 ms). (FOLLOWUPS F308)
12. **F272**, screamers A1c, the nonblocking loop control (10 min). The run is its own control: `$PLAY,A10,4,6,,,,,*`
   with `$PING,*` running 10 s, then `$PLAYX,0,*`, three times. Closes A1c: the loop plays and every ping answers.
   Reopens: an unanswered ping is a stable-radio screamer that F272's detector must catch. F272 stays open for step 15
   and field evidence. (screamers A1c)
13. **F269** and **F270**, the paced A7 and A8 (60 min). One exception to the screamers sheet: A8 streams the env
   file's stock `$WEAP` frames, so use the compiled AR `$WEAP` from `compile.resolve()` instead, at two magazine
   sizes. Control: the as-shipped `--phone-pacing` runs (A7 `QUERY=10` in all three; A8 last `$ALCD` = the second
   magazine minus the count). A/B/A: shipped pacing; zero gap, then the block pause, then `--with-response`; shipped
   again. Re-arm from `compile.resolve()` after each run. Closes F269's pause: switch on blocks of 10 with 300 ms only
   if the shipped pacing loses frames and the pause does not. Closes F270: write with response only if A8 loses
   frames. A run can lock the gun: power-cycle and re-arm. (screamers, runbook Block 2)
14. **F269**, the runt `$SIR` rows, screamers A8b (20 min). Control: 50 arms with the compiled rows as shipped. A/B/A:
   50 shipped, 50 trimmed (trailing empty tokens dropped, one 20-byte packet a row), 10 shipped. Read: BAD FRAME per
   variant, which says whether the runt can go (`$SIR` is positional, F11). (screamers A8b)
15. **F272** and **F274**, screamers A13, our peak writer (40 min). Control: a 20 min run of `$PING,*` alone at the
   same throttle, no lock-up. A/B/A: pings; the shipped recoil writer (`$TMP` t4 only) at its throttle for up to 20
   min; pings again only if the writer run ends clean. Read: the time and frame count at any lock-up, the per-gun
   traffic budget. F274 still needs its three soaks (*Unattended*, below). (screamers A13)

### Group B: one gun and both IR rig boards (1 gun, the laptop MCP, about 31 min)

16. **F449** and **F538**: done 2026-11-22, PASS after the emitter reflash (log; F449 closed).
17. **F322**: done 2026-11-22, CONFIRMED for protocol 10: a hit makes the victim send a second word (log).
   Open: does that word hit a neighbour (two guns, NEXT GAME PREP item 5).
18. **F264**: done 2026-11-22, the code read CONFIRMED (log). F264 stays open for step 39.

### Group C: one gun, its phone, MC and the rig emitter (1 gun, a second phone in steps 30-32, about 165 min)

Tactix-9498 with the green Pixel 5. The rig emitter is the shooter wherever a step needs a hit or a kill (0422 Sitting
A).

19. F548: closed 2026-11-16 as superseded. Nothing to run.
20. **Closed 2026-11-24 at the desk (the emulator tore and dropped the burst; the stage holds the phone's check; both rows closed). Nothing to run.** **F533** and **F416**, a lost spawn write at go-live. **→ 2026-11-22:** 4 relinks and 3 far-phone runs done;
   no start logged `write err`, so neither row is tested yet. F541's tap half PASS (F541 closed; the 17 s
   gap is F684). Next: a start where the spawn write fails in flight. Closes F533: each start that logs
   `write err` fires at go-live or heals once, and no life starts at 0/0. F416: a lost write logs the re-send
   and a closing match. (0426 P1.3, 0424 P1.1, 0422 C.4b)
21. **F532**: done 2026-11-01, PASS (log; F532 closed, its other items are F640).
22. **F530**: done 2026-11-01, PASS 6 of 6 (log; F530 closed).
23. F542: closed 2026-11-16 as superseded by F650 (the lever reloads the weapon in hand). The open swap and reload
   checks are F650's SR5 part 3 and SR22 (*Start here*).
24. The Sniper's 2.2 s bolt (10 min; no open row). Control: the AMR fires its magazine with no lever between shots.
   A/B/A: AMR; the Sniper three times, then with Quick Hands and with Extended Mags; AMR. Pass: one lever pull a shot,
   a press during the bolt fires nothing, the HUD shows BOLT, and the bolt stays 2.2 s with a magazine of 1. (0426
   P2.1)
25. **F277**, a reload that never completes (15 min). Run SR24 first: the 2026-11-29 stall was its desync. Control: a normal Energy Rifle reload completes. Ten tries to
   time out a partial reload on purpose; log every `reload partial` line against the gun's slot. Closes: a repro (brx4
   builds the detector and its `$QUERY` cure), or a clear "no repro in 10 tries". (0422 A.18)
26. **F511**: done 2026-11-22, parts 1 and 2 PASS (log; F511 closed).
27. **F50**: done 2026-11-22, PASS (log; F50 closed). The pain-relief line after a death is F536; on a heal, F685.
28. **F545**: done 2026-11-22: a phone connect mid-match recovers the gun (log). The lobby case is untested;
   the warning is Tony's call (F545 is in MVP DECISION).
29. **F3**: done 2026-11-22, PASS (log; F3 closed).
30. **F340**, the picker with Location off on Android 11 (5 min). The grey Pixel 5, the gun on and unlinked. Control:
   Location on lists the gun within 5 s. A/B/A: on; off (TURN ON LOCATION TO FIND YOUR TAGGER, never "No guns found",
   and OPEN LOCATION SETTINGS opens the page); on (the gun lists within 10 s, no tap). Closes: all three. (runbook
   4.15)
31. **F293**, a second phone's SCAN AGAIN during a headset join (20 min). A/B/A: the second phone taps SCAN AGAIN
   while the headset joins; the second phone idle; SCAN AGAIN again. Log a loop or none, and the join time, per run.
   Result: brx2 decides with steps 99-100 (blocked); no loop in any run closes the load-triggered shape. Reopens: a
   loop; run the runbook's 1.3 bugreport A/B/A. (0422 C.33, runbook 1.5)
32. **F563**, the reconnect's battery cost (up to 30 min, beside steps 23-25, so not in the total). The second phone
   on the lobby, outside a match. Control: the same phone for the same time with its gun on and linked. B: its gun
   off. Closes: the log's waits stay at about 10 s or less for 12 tries, then 30 s and 60 s, and the link rests after
   30 tries (expect about 20 min). Read: the battery drop per hour. (0426 P2.3)

108. **F681 and F678**, the stun clip X17 and "Shields charging" after a stun (30 min). Run 2026-11-22 REFUTED the
   first F678 fix. The new build writes X17 on its own 300 ms after the `$AMMO` zeros, and holds every line 300 ms after
   the expiry stop (`PLAY_SETTLE_MS`). `--bench-volume 90`, a Shields TDM with `config.stun`.
   - Part 1, the cause of F681, on the laptop MCP with the phone unlinked (10 min). Control: `$PLAY,X17,4,6,,,,,*`
     alone (heard on 2026-11-22). A: `$AMMO,0,0,0,1,*`, `$AMMO,1,0,0,1,*` and the X17 frame in ONE write. B: the two
     `$AMMO` rows, then X17 300 ms later. A again. Each by ear: X17 heard or not. A not heard and B heard: the
     `$AMMO` write cuts the clip. Both heard: the hit, not the write, cuts it (then part 2 decides).
   - Part 2, the phone build. A/B/A 10 s / 4 s / 10 s stun, six shield hits each, as on 2026-11-22. Pass: X17 heard
     in every stun, and "Shields charging" heard after every stun. Log: `stun over: stop the stun clip X17`, then the
     `shield_charging` write at least 300 ms after it. Reopens F681: X17 still not heard in B runs. Reopens F678:
     the 4 s stun loses the line again. (FOLLOWUPS F681, F678)
109. **F687**, a silent reboot heal (10 min, P19's setup). A TDM match, a few rounds and one hit. Power-cycle the gun
   and wait for the relink. Pass: no respawn or cocking sound at the heal, the pools and magazines kept, no death.
   Control: a real death and its timed respawn still play the spawn sound and line. Log: the revive write shows
   `$PLAYX,0,*` right after `$SPAWN,,*`. Reopens: the sound still plays (then the stop does not cut the gun's own
   `$SPAWN` audio, and the heal needs another path). (FOLLOWUPS F687)
110. **F684**, the relink ladder near go-live (25 min, step 20's setup and `cycle.sh`). Four forced relinks at
   go-live minus 1 s. Pass: no gap longer than about 12 s (it was 17.4 s on 2026-11-22), and no flap (a link that
   drops again within 20 s). Log per slow run: `reconnect: 1 timeouts, releasing GATT and scanning`, then
   `fresh advert heard` or `no fresh gun advert`. Read: a slow run that heard no fresh advert means the gun was not
   advertising yet, and the wait is the gun's, not the phone's. (FOLLOWUPS F684)
111. **F685 and F536**, the heal line (10 min, a Shields TDM match with a Male voice, a phone over CDP). The head's
   `$PSET` t15 is empty. MVP has no medkit or heal source yet, and the laptop MCP cannot write while the phone holds the
   link, so drive the phone's live engine over CDP (adb webview forward). Drain health first, since a hit takes the
   shield before health: `window.brx.engine._write(['$LIFE,-20,0,0,*'], 'bench F685 drain')`, and check that the HUD
   shows 25 health. Then heal: `window.brx.engine._write(['$LIFE,20,0,0,*'], 'bench F685 heal')`. Pass: "Ugh, that's
   better" (`VA7`) plays ONCE, and the phone log shows `healed`. Control: three lethal hits and their respawns, and
   one shield refill. Pass: no "that's better" at any of them. Reopens F685: the line plays twice (the gun still holds
   t15) or not at all. Reopens F536: the line after a death. A laptop `$LIFE` with no phone (as on 2026-11-22) is
   silent now: that is expected, not a fail. (FOLLOWUPS F685)
112. **F709**, which stun row leaves the gun's sound alone (10 min, one gun, the rig emitter, MCP only, `$VOL,65`).
   Each part: write the row, fire one proto-8 word, then `$PLAY,VA33,4,6,,,,,*` at +2 s and at +7 s.
   (a) `$SIR,8,0,X17,23,0,0,1,,*`: expect X17 at the hit, silence at +2 s, VA33 at +7 s.
   (b) `$SIR,8,0,X17,8,0,0,1,,*`: expect X17 at the hit and VA33 both times. Then (a) again as the control.
   (c) With the row of (a), send `$PLAY,VA33,1,6,,,,,*` at +2 s: is it heard, and is it quieter?
   **Decision rule:** if (b) is heard at +2 s in 3 of 3, the stun row moves off function 23. Then F681 and F678 return.
   End with the normal arm: these rows replace the match's `<8,0>` row. (FOLLOWUPS F709)

33. **F618**, AP on the AMR, the Burst Rifle and the USP after the re-key (30 min). A Tactix-XXXX victim with
   identical fn 1 rows at `<0,3>` and `<4,0>`, t7 = 0. Control: frames on the old key `<0,3>`. A/B/A per weapon: old
   key, AP key `<4,0>`, old key, frames differing only in t3/t4; log the emitter, word count, decoded key, magnitude,
   crit bit, shot timing and `$HIR` sensor. Then the full AP frames against HP, armour and shield, with t6 = 0 on the
   AMR and the Burst, and t6 = 100 once. Closes: emission and trigger unchanged, every AP word registers, fn 2 drains
   HP alone, and no crit lands under AP; brx3 then lifts the compiler's AP guard and adds the three pairs. Reopens: a
   lost word or a crit under AP; the guard stays. (FOLLOWUPS F618)
34. **F515**, the CLI's teammate check (5 min). Two CLI-armed guns, TDM. Control: on different teams a hit does
   damage. A/B/A: different teams, same team (no damage), different teams. Closes F515's last open check. (FOLLOWUPS
   F515, 0422 C.1)
35. **S57**, the callout bus (55 min). Both guns with the `<15,0>` row from `compile.resolve()`; the rig receiver at
   A's domes is the emit control. A/B/A as Block 7 writes each step (a live, dead, live sender; field 4 per team; fn
   28, fn 34, fn 28). Closes: B hears 5/5 from a dead sender, field 4 = 2 answers whether the callout team is a
   constant 2, duplicates land within 600 ms, and fn 34 answers whether dead players hear callouts. Restore fn 28,
   then power-cycle both. (runbook Block 7 steps 1-10)

101. **F638**, the SMG headset backlog (25 min). **Closed 2026-11-16 (superseded by F661; ES4 holds the check).** The rig receiver at the target's headset. Control: a
   single-emitter weapon stops its words at release. A/B/A: that weapon, the SMG held for 3 s, that weapon; then the
   Shotgun (also two words). Read: the time and count of headset words after release. Then the SMG with t1 = 0 and t12
   empty (barrel only: expect no words after release) and the SMG at t14 = 250 (expect no tail), the two fix candidates.
   The desk cause: the shooter's headset spaces words at least 200 ms apart, and the SMG fires every 100 ms. The
   FOLLOWUPS row holds the rest; the fix itself is Tony's call. (FOLLOWUPS F638) **→ 2026-11-01:** partial and confounded (log). Run again with long holds on a target that stays alive.
102. **Energy Rifle heat per shot** on the shipped frame (20 min). Two bench reads of the same frame (t24 6, t38 150)
   disagree: about +3 a shot and a lock after about 30 rounds (2026-09-17, `Tactix-E20D`), against about +1 a shot and
   a lock at 100 after 76 rounds in 11.6 s (2026-09-18, `Tactix-FE30`). Arm each gun in turn with the Energy Rifle
   from `compile.resolve()`. Control: one single shot from cold reads `$ALCD` token 5 above 0. A/B/A: gun 1, gun 2, gun
   1, each a held full-auto burst from cold to the lock; log token 5 per round, rounds to the lock, and seconds. Closes:
   both guns agree, and the number goes into the weapon's `caution` (it shows on the MC console) and `heat.per_shot`
   (the balance sims). Reopens: the guns differ, so the caution states the range and the sims keep the faster lock.
   (post-mvp F229) **CONFIRMED 2026-11-01 (0.4.32, `FE30` and `E20D`):** both guns locked at heat 100 after 76 rounds from
   300, about 1.3 heat a round, one round about every 0.15 s. Heat at 290/280/270/260/250/240/230 read 16/30/42-43/55/67/80/92.
   A held lever vented 100, 65, 30, 0 over 0.5 s and refilled 0.15 s after release, debiting exactly the 76 used. The
   caution now says about 75 rounds. `heat.per_shot` and the sims are not changed here (brx3, for Tony).
103. **F575**, Energy Rifle cooling between bursts (10 min, one gun). From cold, five 2 s bursts with 3 s gaps; log
   `$ALCD` token 5 at the end and start of each burst. Closes: whether heat falls while unlocked (the sim's
   `cool_per_s` 0 assumes not). (FOLLOWUPS F575)
104. **F575**, the Charge Rifle's cooling curve (10 min, one gun). A full charge, then no input; poll heat every
   200 ms for 5 s, three times. Closes: the decay's shape and floor (the bench saw 56 to about 25 in 1.3 s; the sim cools
   in a straight line to 0). (FOLLOWUPS F575)
105. **F575**, a second charge on leftover heat (10 min, one gun). A full charge, then a second full charge at once,
   then again after 1 s and 3 s; log heat after each. Closes: whether charges stack and when the gun locks. (FOLLOWUPS
   F575)
106. **F575**, the Charge Rifle lockout length (10 min, one gun). Drive heat to the lock (charges back to back), time
   from the lock to the next shot that fires, three times. Closes: whether `lockout_ms` 4800 still holds. (FOLLOWUPS
   F575)
107. **F641**, a headset dropped mid-match (15 min). A phone-hosted TDM game. Control: a hit with the shooter's
   headset on lands both words. B: switch the shooter's headset off mid-match, fire one round every 5 s for 60 s at a
   live target, and log each `$HIR` and the phone's headset state. Then the headset on again. Read: when, if ever, the
   gun stops firing or landing. The manual waits for this. (FOLLOWUPS F641)

### Group E: two guns, both phones, MC and the grey Pixel as a station (2 guns, 3 in step 53, about 215 min)

Tactix-FE30 is player 1 and Tactix-9498 player 2 (0422 Sitting C).

36. **F395** and **F21**, glances at install (5 min, eyes; the Pixel 4 and the Pixel 10 too). No control: both close
   on sight. F395: the first cold launch shows the plain background, no stretched logo, on every phone. F21: nothing
   sits under the status bar or the display corner on the Pixel 4 and the Pixel 10. (FOLLOWUPS F395, F21)
37. The F579 weapons on the gun (10 min; no open row). Control: the AR's `$HIR` reads 9 a round (the catalogue's value; the 2026-11-01 bench read 9). A/B/A: AR; the
   Shotgun (`$HIR` 19, then 20 about 88 ms later; three pulls kill a full Standard target) and the USP (10 a hit,
   magazine 12); AR. Taps for 5 s: no two rounds closer than t14 (USP 190 ms, Shotgun 400 ms). Ask Tony how each
   feels. A mismatch goes back to the F579 caveat in balance-decisions.md. (0426 P1.4) **→ 2026-11-01:** AR 9 a hit; Shotgun 19 + 20 per pull, 30 to 74 ms apart, and 3 pulls killed a full 115. The USP
   is left (F542 was in the way).
38. **F438**, the self-hit restore path (15 min). Control: the other player's hit moves the victim's pools. A/B/A: 5
   sniper shots at a wall 1 to 2 m away in TDM, then FFA, then TDM; log every `$HIR` shooter id. Closes: an own word
   comes back and logs `self-hit: own shot ... restored` (or revived), with no hit or death on the HUD, MC or the
   recap. Reopens: a `booked as a down by nobody` line. No own word in the room: say so; the row stays open. (0422
   C.1)
39. **F264**, a live stall (opportunistic: only if a gun stalls in this group, no extra minutes). Control: MC shows
   `pool_stale: no_fire` on the stalled gun. Before any force respawn, send `$LIFE,<hp>,0,0,1,*` then `$HLED,,6,*` and
   watch for a trigger answer. Closes: the two frames cure a real stall, and the next death still shows the native
   flash (A16). (FOLLOWUPS F264)
40. **F298** and **S57**, a two-phone Shields fight (15 min). Read only: the pass is a read of a live match, so there
   is no B to change. Control: a single `$IRTX` callout word received alone. Closes F298: the recharge cues and the
   pool readout are right on both HUDs. S57: each kill names the victim on the other gun (DOWN 250 to 800 ms after
   DOWN_BY), with no collision. (0422 C.19)
41. **F461**, the spawn fill's `$HP` (10 min). Ten Shields spawns on player 2. Control: a spawn with no hit logs the
   answered line. A/B/A: a spawn with no hit, three spawns hit within 1 s, a spawn with no hit. Closes: every lost
   fill logs "measured from the full shield", and the HUD shield matches `$LIFE`. No lost fill in 10: INCONCLUSIVE
   again. (0422 C.18)
42. **F459**, an EMP inside a reconcile window (15 min). Stun on (`{"stun": {}}`), the Charge Rifle as the source.
   Control: an EMP with the link up (no fire for 10 s, then the old magazine). A/B/A: control; 3 EMPs within 3 s of a
   relink's reconnect, one stun expiring inside the window, one with Rockets held; control. Closes: one restore, no
   fire while stunned, live counts after. Stun off after. (0422 C.20)
43. **F460**, X2: a station revive (10 min). Control: a timed respawn shows the full magazine. A/B/A: timed, station
   revive, timed. Closes: the reviving pull is not a round (full magazine), and protection ends about 2 s in. (0422
   C.21)
44. **F436**, a held heavy survives a resume (10 min). Control: with the app in front, a pull fires a Rocket. A/B/A:
   control; 30 s in Android Settings, back, `relink()` (the first pull fires a Rocket, no `gun fired slot 0` line);
   control. Three trials: hold enough Rockets. Then hold through the last Rocket's switch-back and log any primary
   round. (0422 C.13)
45. **F447**, no take at the stack cap (10 min). Control: under the cap a claim takes the item. A/B/A: under the cap
   (a take); at 4, a full dwell takes nothing (no TOOK, the item stays); fire one Rocket, back under the cap, and the
   same claim takes it. (0422 C.14)
46. **F442** and **F396**, the Rockets pip and timer (5 min). Control: a primary dims, then shines green once when the
   next round is due. A/B/A: the primary, Rockets, the primary. Closes: the Rockets gauge does the same, and the timer
   does not jump after a respawn with Rockets held. (0422 C.25)
47. F379: closed 2026-11-16 as a duplicate of F650; SR22 runs its A/B.
48. **F463**, clip timing and the hill sounds (15 min). Control: the four hill sounds on `standard`. A/B/A: standard,
   the silenced preset, standard. Closes: each line in the 87-id table starts when the one before ends (the heavy
   takes, X17 and VSF at the 2.5 s default are the baseline, not a fail), and all four hill sounds play under
   silenced. (0422 C.22)
49. **F536**, VA7 while down (10 min). Read only: the fault has never reproduced, so there is no change to make.
   Control: an ordinary death plays no VA7. A Toxin Rifle lethal tick, three times, with the victim gun's rx stream
   captured. The row names no closing result: a captured VA7 goes to brx4. (0422 C.12, FOLLOWUPS F536)
50. **F296**, the down pattern (5 min, eyes). Control: a hit flash on a live player. A/B/A: hit, down, hit. Closes:
   Tony reads the slow down loop as "down". Reopens: it still reads as a hit; the steady, dim pattern of
   led-language.md is needed. (FOLLOWUPS F296)
51. **F592** part 1, `$ALCD` latency under load (10 min). Full capture on both guns. Control: the station not
   scanning. A/B/A: off, scanning, off. Read: the `$ALCD` notification latency, which says whether the 250 ms
   late-round bound can close a swap the gun took. (FOLLOWUPS F592)
52. The F342 scan-flood baseline (20 min; a decision row). Read only: a baseline for Tony's decision, with no change
   to test. A KOTH match, every phone on the hill, 5 min. Read per phone: adverts a second, scan restarts, flood-guard
   trips, presence gaps, gun write latency and dropped writes. (0422 C.30)
53. The EMP perk (45 min, 3 guns; no open row). Thrower Tactix-9498 with the EMP perk, a Tactix-XXXX victim and a
   Tactix-XXXX teammate, friendly fire off. Controls as 0426 writes them: a blocked LEFT sends no IR; a Charge Rifle
   hit with the stun off does plain damage; a cloth at 3 m gives no `$HIR`. Pass: P2.5 to P2.11 of 0426. The perk
   stays hidden until they pass. (0426 P2.5-P2.11)

### Group F: hills and stations in a 12 m hall (2 guns, both player phones, the grey Pixel and the Pixel 10 Pro as stations, about 125 min)

54. **F525**, two hill points (15 min). F537 closed on 2026-10-26 from the 2026-10-17 bench. Control: both points on,
   player 1 on A for 60 s with no "different point" line. 5 runs. Closes F525: `different point` 2 to 3 s after A
   stops (never over 4 s), and the HUD moves to B's owner. (0424 P2.1)
55. **F526**, a taken station beside a claimable one (15 min). Control: with both items there, player 1 claims the
   louder station. 5 runs. Closes: player 1's claim ring runs at station 1, and the item is granted. (0422 C.35)
56. **F440** and **F383**, the hill off the ground (20 min). Control: 1 m clear reads IN at the start and end of each
   pass. A/B/A: flat on the ground, 20-30 cm up on a box, flat; each at the default (-78 since 2026-10-17) and at -80
   dBm. Log the build and the player's advert tx power each pass. Read: IN or OUT and dBm at 1, 5, 7.5, 9 and 12 m
   clear, and 2.5 and 5 m body-blocked. Result: to Tony, with the 8 dB advert-power asymmetry. (1017 P2.1)
57. **F383**, the 10% larger hill (10 min). Control: as step 56. Read the flat phone's edge at 5, 5.5, 7.5 and 8.25 m.
   Closes: the lone player's edge moves out about 10% (from about 5.2 m to 5.7 m). Reopens: under 5% or over 20%; the
   ladder goes back to brx5. (1017 L5)
58. **F452** (c), entry fairness (15 min). Control: a phone at 12 m for 30 s is never IN. 3 runs per phone from 12 m
   to 5 m. Closes: a phone with a median gap of 500 ms or less enters within about 2.5 s; a slower one within its
   pinned bound (3.75, 4.75, 5.75 s). (0422 C.9)
59. **F345**, the respawn radius on the phone station (10 min). Control: the station logs `threshold -70 dBm`. A/B/A:
   in from 6 m, out, in. Closes: PRESENT at 2.5 to 3.5 m, and `left` within about 1 m past the edge. (0422 C.32)
60. **F443** and **F365**, the station's holds (10 min). Control: locked, RANGE opens only after the 5 s hold. Closes
   F443: MC LINK also needs the 5 s hold. F365: with no match, a tap and a knock do nothing, a 1.5 s hold opens RANGE,
   and the edit reaches MC as EDITED ON STATION. (0422 C.24)
61. **F448**, a hill that left (10 min). Control: LOAD works with the hill present. A/B/A: present, BACK TO HUD in
   RECAP, restored. Closes: the KOTH LOAD refusal and ITEMS name the hill, RESTORE restores it in one tap, LOAD works,
   and DISMISS clears the line. (0422 C.10)
62. **F464**, dense KOTH adverts (20 min; only with a labelled dense-advert APK, else skip). Control: the shipped
   advert rate. A/B/A: shipped, dense (about 100 ms), shipped. Read: capture rate against gun write latency, which
   sets the KOTH scan budget. (0422 *Not in this sitting*)

### Group G: the Sticks (every Stick on USB, MC, both player phones, one gun, the rig receiver, about 327 min)

The procedure is 0422 Sitting B; run it with the m5stick-bench skill.

63. Reflash every Stick from main (15 min). Control: a Stick on its old build shows STICK FIRMWARE TOO OLD in MC's
   station list. Pass: `app_ver` reads `h8-0.4+` and the checkout's 10-character sha, no `_dirty`, and the line is
   gone. Unplug each Stick when done. (0426 P1.0, 0422 B.0)
64. **F434**, the powerup claim distance at -45 dBm (35 min). Control: STATUS after `RANGE CLEAR` reads `threshold=-45
   threshold_src=default`. Closes: on both phones the weakest 30 cm median is at least 4 dB above -45, and the
   strongest 3 m median at least 4 dB below. (0422 B.16)
65. **F383** and **F440**, the Stick hill ladder (20 min). Every mark runs body-blocked (the body between the phone
   and the Stick), as B.13 does. Control: STATUS shows the default on its `LINK` line: -78 since 2026-10-17 (B.13 was
   written at -75). Closes: IN at 5 and 7.5 m, OUT at 12 m, every time; 9 m is the edge. A shortfall moves the
   default, never a per-phone value. (0422 B.13)
66. **F399**, **F380** and **F425**, nine claims (12 min). Control: the first claim with one phone alone. Closes: each
   confirm within about 1 s; a slow grant shows CONFIRMING, never NOT ANSWERING; after another player's take, no
   countdown and no TAKEN hint. (0422 B.18)
67. **F417**, a true race (20 min). Control: one phone alone gets every respawn. Closes: one grant per respawn, after
   an advert naming the winner, with the same taker in the Stick's `CLAIM` line and both phones' logs. (0422 B.17)
68. **F450**, after the A2 alignment (10 min). Control: a fresh spawn shows available. Closes: the Stick stays taken,
   and its taken countdown floors at 1. A TOOK row before the reconnect means the run does not test F450. (0422 B.19)
69. **F345**, the Stick respawn radius (10 min). Control: STATUS shows `threshold=-57`. Closes: as step 59. (0422
   B.20)
70. **F388**, RANGE refused under the lock (10 min). Control: unlocked, the hold opens RANGE. A/B/A: unlocked; locked
   at LOAD, then mid-match (both refused, threshold unchanged); unlocked. (0422 B.5)
71. **F504** and **F391**, the saved state (10 min). Control: the first boot is unassigned. Closes F504: a reboot
   keeps config, hill and lock; released and rebooted, it is unassigned and unlocked. F391: the lock comes back as it
   was, not cut to 120 s (B.3's 120 s line predates the F391 build); log `lock_s`. (0422 B.3)
72. F397: closed 2026-11-16 as a duplicate of F642; P2 part 5 runs its check.
73. **F389**, LINK OFF and MUSTER (10 min). Control: LINK HELD keeps the socket. Closes: MUSTER with a lobby push,
   then LINK OFF, each drops the socket (MC shows it offline). The mDNS half needs a native Windows MC: log it as not
   run otherwise. (0422 B.7)
74. **F386**, MATCH OVER (15 min). Control: a timed whistle freezes the hill (passed 2026-09-26). Closes: B.9 (a) to
   (d), the hill freezes on an early end, MUSTER and an offline restart, and a phone hill stops at a timed whistle
   too. (0422 B.9)
75. **F374**, a HELD Stick carried out of Wi-Fi (10 min). Control: an arm that stays in Wi-Fi shows EMPTY until START.
   Closes: the carried arm shows READY within a second, and no phone claims before `first_at_s`. (0422 B.10)
76. **F453**, a baseline (5 min). Read only: no fix exists yet, so the step records the loss. Pull the Stick's Wi-Fi
   in the second after a grant. Read: whether MC gets TOOK, and `actions_dropped`. A lost claim is expected; the row
   closes only with the acked claim. (0422 B.11)
77. **F353**, the phone side of the advert gaps (10 min). Control: the Stick's own gaps (median 106 ms, max 953 ms).
   Closes: no phone-side gap over 1 s in 2 min at 1 m. (0422 B.12)
78. **F519**, the buttons (20 min). Control: an unlocked 5 s A hold on STATS opens RANGE (never a B hold on home: it
   arms a RESET). Closes: B.1 (a) to (e), each with its screen and serial line. (0422 B.1)
79. **F521**, the per-tick behaviour (20 min). Control: (a), the IR beacon every 5 s in bench HILL on the rig
   receiver. Closes: (b) to (e) of B.2. (0422 B.2)
80. **F508**, the live redraw (10 min). Control: a forced repaint by a button. Closes: every countdown second, the
   link icon and the JOINING dots update, and nothing freezes. (0422 B.4)
81. **F392**, the unlocked click (10 min). Control: an unlocked click restarts the Stick before the sequence. Closes:
   after LINK OFF, LINK HELD, LINK RECONNECT, one click restarts it; on a fail, log the PMIC lines. (0422 B.8)
82. **F398**, the countdown screen (5 min, eyes). Control: the simulator's layout clears NEXT SPAWN by 9 px. Closes: a
   photo (sha logged) shows the ring clear of NEXT SPAWN. (0422 B.15)
83. **H8**, `held` against `muster` (45 min). A/B: 5 min of advert gaps in each mode, and the drain over a 15 min
   match in each, with a USB power meter. A measurement: with no meter, log the drain as not measured. (0422 B.14)
84. **F452** (b), optional: the Stick loop under a flood (20 min). Time the loop during a scan flood (the player-sim
   board gives a lower bound only). Closes: it stays under its tick budget. (FOLLOWUPS F452)

### Group H: the field network (1 gun, two phones with mobile data, MC, a router with no uplink, about 50 min)

85. The backhaul is a fallback (15 min; F595 is a desk row). Control: before the match, with the tunnel up, every
   phone stays on the LAN and MC logs no new hello. Pass: as 0426 P2.4 and its two variants. (0426 P2.4)
86. **F311**, the MC link on a no-internet field Wi-Fi (20 min). Mobile data on, tunnel off. Control: the phone binds
   on a Wi-Fi with internet. A/B/A: uplink in, uplink pulled, uplink in. Closes: the phone binds over the LAN and
   stays bound for a full match, the sweep finds MC, and a Wi-Fi drop mid-match redials. (FOLLOWUPS F311)
87. **F309**, the transport on two Pixels (15 min). Control: read (1), what the plugin reports with Wi-Fi and data
   both on. Closes: (2) two phones on cellular through the tunnel read `2 of 2 phones · 2 on cellular`; (3) one on the
   field Wi-Fi drops to zones; (4) data off mid-lobby drops the count within one heartbeat; and a Wi-Fi-only match
   names no phone OFF-GRID. (FOLLOWUPS F309)

### Group I: outdoors, 25 m or more in shade (2 guns and headsets, the rig, a 30 m tape, about 165 min)

Tactix-9498 shoots and Tactix-E20D is the target (0426 P3), both from `compile.resolve()`, the target at full Standard
health, a full capture. Indoor range is bounce: no range claim indoors.

88. **F232**, the first two pulls (15 min). Same value, same mark. Control: 10 shots 2 s apart. A/B/A: 2 s apart, as
   fast as possible, 2 s apart; then groups of 4 with 10 s between. Closes: misses do not cluster on pulls 1 and 2.
   Reopens: they cluster; every ladder below discards the first two pulls of a full magazine. (FOLLOWUPS F232)
89. **F580** and **F308** part 3, the Shotgun's two words (20 min). Control: a cloth over the target headset at 5 m
   gives 0. Five pulls at 5, 10, 15, 20 and 30 m. Read: where a pull drops from 39 to 19 (the headset word stops) and
   to 0 (the gun word at t2 30 stops). Closes F580's Shotgun half and F308 part 3. If the headset word lands as far as
   the gun word, F579's Shotgun call reopens. (0426 P3.1)
90. **F580** and **F567**, melee at t2 60 (20 min). Control: a cloth at 1 m gives 0. Five strikes at 1, 2, 3, 5 and 7
   m: the longest distance that hits. Then at that edge, A/B/A: t2 60, t2 40, t2 60. Closes F580's melee half, and
   F567 (does a lower t2 cut reach on a real headset; the U002 proxy said no). (0426 P3.2, 1017 P3.1) **→ 2026-11-02:** run MN2 (the night range sheet) in its place: it measures the same reach, day against night.
91. **F606**, hit odds against t2 and distance (20 min). Control: a cloth at 10 m, t2 100, gives 0. The AR at 10, 20
   and 30 m, t2 100, 60 and 30 (only `range_outdoor_pct` changed), t2 100 again last, ten pulls a cell. Read: hits per
   cell; brx2 models the curve from it. (0426 P3.3)
92. **F275**, the headset word against t13 (60 min). The Shotgun with t13 edited, at 5 m and 25 m. A/B/A: t13 100
   first and last. Closes: a t13 that lands at 5 m and not at 25 m, with the closing 100 matching the opening one.
   (runbook Block 5)
93. **F231**, the shaded t2 ladder (30 min). t2 30, 40 and 100, full magazines, the first two pulls discarded (step
   88). A/B/A: t2 100 first and last. Closes: the reach at 40 and 100; Tony then keeps the Shotgun, Breacher and Haze
   at 30 or moves them to 40. (levers §20)
94. **F157**, after the next field match (opportunistic: only after a real field match, no bench minutes). Control:
   the 2026-10-17 bundle's 49 to 130 offers a minute. Read the MC log. Closes: no `log_offer` burst, and the LOGS
   button works after the match. (FOLLOWUPS F157)

### Group J: the MacBook (no gun, about 20 min)

95. **B21**, `BrxDebugPlugin.swift` compiles and runs (about 20 min). Control: the Android toggle shows its state in
   the diag panel. Closes: the iOS switch builds and shows its state, or UNSUPPORTED below iOS 16.4; Tony then picks
   the iOS distribution path. (bench-mac step 1, the iphone-build skill)

**Unattended (no sitting).** F274's three two-hour `recoil-oscillate` soaks, screamers Phase C runs 1 to 3: one gun
and the laptop.

#### Optional fix checks (closed rows or no row, about 35 min, not in the total)

96. The console's restore and armory banners, O1 and O2 (15 min, no gun, after END; no row). Control: a scratch home
   with no files shows neither banner. Pass: as 0422 C.36. (0422 C.36)
97. No config and the headset (10 min; closed rows, Group C's kit). Control: a normal push acks with an `$ALCD` echo.
   Pass: as 1017 L3. (1017 L3)
98. A hill banks only with a living owner (10 min; a closed row, Group F's kit). Control: a hill with a living owner
   on it banks HELD time. Pass: as 1017 L4. (1017 L4)

#### Blocked: needs a scope and Tony's decision (1 gun and its headset, about 30 min, not in the total)

Needs a scope on the radio module's reset line and an opened gun; `hardware/inventory.md` lists no scope. Tony decides
first.

99. **F293** (a), the radio reset from cold boot (15 min). Control: with the headset linked, the line shows no reset.
   A/B/A: linked; cold boot with no phone and no headset in range, timing each reset; linked. Closes the lead: a reset
   about every 6 s with no headset answer matches the 5-12 s drop loop. Reopens: no resets, so the loop has another
   cause. (FOLLOWUPS F293, code read 2026-10-26)
100. **F293** (b), a `$DPLAY` clip over 6 s with the headset linked (15 min). Warning: a long `$DPLAY` clip is the
   screamers A1 lock-up recipe, and it may lock the gun. Read [`manual/sound.md`](manual/sound.md) first, and Tony
   decides. Control: a clip under 6 s on the same channel, no reset. A/B/A: short, long, short, scoping the same line.
   Closes: a reset during the long clip only ties the gun lock-ups to the link drops. Power-cycle after any lock.
   (FOLLOWUPS F293)

F444 is blocked too: it waits for the enemy-captured card build.

**Not in this sheet.** Q13 and F537 closed on 2026-10-26 (brx2, from the 2026-10-16 and 2026-10-17 logs).
F595 is a desk row; its bench half is step 85.

## History

Parts 1 and 2 ran on 2026-09-26 and 2026-09-28, and the Part 3 standard sheet ran on 2026-10-02; the results are in
the experiment log under those dates. The 0.4.24 re-bench ran its P1 on 2026-10-17, and the 0.4.26 sheet never ran:
NEXT carries every open step of both. The run sheets that NEXT no longer needs are archived. The levers and screamers
research sittings, with the list of what already ran, moved to [`post-mvp.md`](post-mvp.md) §9 on 2026-10-27: they
gate post-MVP rows, or MVP rows that NEXT now runs. Older order text: `git log -p -- docs/bench-plan.md`.

## Rules for every sitting

Run the pre-flight in [`gotchas.md`](gotchas.md) → *Before a bench session* first. The bench volume, the MC restart
rule and the close: the [`bench-session` skill](../.claude/skills/bench-session/SKILL.md).

## Equipment key

- **2 guns**: shooter A and victim B, armed as in [levers "Roles and arming"](bench-firmware-levers-2026-09-19.md#roles-and-arming).
- **Rig**: the ESP32 IR rig (its ports: [`gotchas.md`](gotchas.md) → *Before a bench session*).
- **Outdoor**: a range of 25 m or more, in shade.
- **Ears**: Tony listens and judges a sound.
- **Phones + MC**: both Pixels and Mission Control, for a real match.

Short names: **levers** = [`bench-firmware-levers-2026-09-19.md`](bench-firmware-levers-2026-09-19.md),
**screamers** = [`bench-screamers-2026-09-19.md`](bench-screamers-2026-09-19.md).

## Desk work (no gun)

The HANDOFF lanes point here. Each item names its row, its lane, and what blocks it.

| row | lane | the work | blocked by |
|---|---|---|---|
| **F300** | levers and screamers | decode the remaining `$QUERY` sound/gyro/per-slot loop before extending arming read-back | stock-image/capture decode |
| **F269** | levers and screamers | switch the block pause on, and decide the runt `$SIR` rows | NEXT steps 13 and 14 (A7, A8, A8b) |
| screamers Phase B: **F270**, plus one new row per trigger that Phase A reproduces | levers and screamers | one rule in code per reproduced trigger (write with response; the `$PB*`/`$AS` deny list) | NEXT steps 12 to 15 |
| **F285** | levers and screamers | desk table is done; replace its UNMEASURED cells only from recorded bench results | post-mvp §9 research sitting 2, steps 1 and 3-5 |
| **F274** | playtest and node | measure the recoil writer's BLE write budget and complete the hardware soaks | NEXT step 15 (A13) and the three two-hour hardware runs; S55 is shipped |
| **F277** | playtest and node | a detector for a reload that never completes | NEXT step 25 (a repro) |
| **F281** | weapons and perks | move Quick Hands onto `$TMP` t6 in one piece, or not at all | post-mvp §9 research sitting 2, step 4 (t6 absolute or additive) |
| **S50** | weapons and perks | Extended Mags on `$TMP` t9 (one write per life, after `$SPAWN`, then an `$AMMO` fill) | post-mvp §9 research sitting 2, step 2 (per slot or not) |

## Preconditions (build these first)

| tool or change | blocks | row |
|---|---|---|
| Screamers Phase B rules in code | Phase D | after NEXT steps 12 to 15 |
| The lock-up detector's bench validation (built) | Phase E | F272 |
| Block pacing switched on, at the A7/A8 values | Phase C and D results that count | F269 |

## Which sheet owns what

| sheet | status | owns |
|---|---|---|
| [`bench-rebench-0422.md`](bench-rebench-0422.md) | live, ran in part 2026-10-16 | the procedure of most NEXT steps (Sittings A, B and C) |
| [`bench-0426.md`](bench-0426.md), [`bench-field-1017.md`](bench-field-1017.md), [`bench-rebench-0424.md`](bench-rebench-0424.md) | live, procedure only | the NEXT steps that cite 0426, 1017 and 0424 |
| [`bench-2026-09-24.md`](bench-2026-09-24.md) (runbook) | live, procedure only | Blocks 1.5, 2, 2b.3, 5 and 7, as NEXT cites them |
| [`bench-screamers-2026-09-19.md`](bench-screamers-2026-09-19.md) | live, P0 | the screamers: Phases A-E (A1, A2 done) |
| [`bench-firmware-levers-2026-09-19.md`](bench-firmware-levers-2026-09-19.md) | live | §20 for NEXT; the rest is post-MVP research (post-mvp §9) |
| [`bench-mac-2026-09-29.md`](bench-mac-2026-09-29.md) | live, never ran | B21's iPhone steps (NEXT, the Mac group) |
| [`bench-sticks3-2026-09-23.md`](bench-sticks3-2026-09-23.md) | method | the M5StickS3 bring-up gates; run with the `m5stick-bench` skill |
| [`bench-grenade.md`](bench-grenade.md) | post-MVP method | the grenade and hill rungs (every open rung gates a post-MVP row) |
| [`capture-runbook.md`](capture-runbook.md) | method | how to take a capture; no status |
| [`FOLLOWUPS.md`](FOLLOWUPS.md) MVP BENCH, and [`post-mvp.md`](post-mvp.md) | register | the ids (MVP, then post-MVP); this plan is the order |

Every other bench sheet is archived: grep `docs/archive/`, and open no step from it.
