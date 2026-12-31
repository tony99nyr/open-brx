# Post-MVP: ideas and the roadmap

Updated: 2026-12-31 (see experiment-log/2026-12.md for the day's changes).

The ideas and roadmap list: real work, not scheduled for MVP. Open MVP work is in [`FOLLOWUPS.md`](FOLLOWUPS.md);
what is done is in [`archive/followups-closed.md`](archive/followups-closed.md). Ids stay unique across all three
files. To schedule a row for MVP, move it to `FOLLOWUPS.md` with its id and say why in the row.
The readable roadmap over these rows, by theme, is [`post-launch.md`](post-launch.md); what 1.0.0 ships is
[`release-1.0.md`](release-1.0.md).

Groups: 1. Modes, extensibility and spectating · 2. Stations, the grenade and the Stick · 3. Weapons, perks and balance · 4. Audio and voice · 5. Lights · 6. Phone HUD and Mission Control · 7. Protocol, firmware and research · 8. Hardware, tooling, the site and the docs · 9. Old bench rungs · 10. System proofs · 11. Low ledgers.

## 1. Modes, extensibility and spectating

- **F655 🟡** Juggernaut mode (Tony's idea, game 2026-11-01). One player is the Juggernaut, and the role moves mid-match. MC is not live in play, so the phones must pass the role without MC. brx2 adds a feasibility note to the F651 proposal. `decision`.

- **E2 🟠** one `register_mode(name, engine_cls, meta, preset, scorer)` replacing the four hardcoded touch points. *(2026-09-11 late: `modes/registry.py` exists and `driver.build_engine` dispatches through it — E1's seed; the other three touch points are still hardcoded.)*
  (`modes/driver.py build_engine`, `mc/state.py MODES`, `mc/presentation.py MODE_PRESET`, `mc/scoring.py`). `build`.

- **E3 🟡** unify `gameconfig.py` (CLI dataclass) and `mc/types.py GameConfig` (wire TypedDict); publish a JSON Schema. `build`.

- **E4 🟡** "How to add a game mode" contributor doc with a ~40-line worked `GameEngine` subclass. `build`.

- **E6 🟡** first-class sound-pack abstraction (a named `event → sound` set you select; gun ids and/or phone clips).
  Supersedes B14. `build`.

- **E7 🟢** `.LTP` import/convert + gun-load tool (`mcp/tools/ltp_convert.py` exists; the per-gun USB load is manual, B11). `build`.

- **B17 🟡** tutorial mode (`TutorialEngine`, audio-guided, event-gated). `build`.

- **S3 🟠** extraction on the phone path, HUD-driven (ARC Raiders / Fortnite Sprite reference): zone presence from the
  station beacon on the player's own gun; call → window → close timers on the node with `extraction_tick`; a wallet;
  hard end at expiry (`raid_ending` → `raid_over`); MC reconciles wallets at recap. Port `modes/extraction.py`'s rules,
  not its transport. `last_survivor` stays opt-in. `build`. **Note (2026-09-25, F405):** the `extraction` and `bomb`
  station kinds are hidden from the ARMORY kind picker for MVP (Tony: "so mvp for utility is respawn station,
  pickup, hill"); both keep their code, their type and their recap label, so an old assignment of either still
  renders.

- **F377 🟡 SOLO LMS NEVER PICKS A WINNER.** Found by the Q13 polish (Codex Sol, 2026-09-25): solo LMS now
  registers hits and credits kills, but survival scoring (`scoring.py` ~974) decides by team, so a one-team match
  ends `undecided` even with one player alive. Decide the last survivor by player in a one-team game. Predates
  Q13; LMS is still `proven: False`. Moved here 2026-09-25 with Last Man Standing itself: Tony, on the MVP mode
  list, "Last Man Standing is post-MVP too" — do not build this fix for MVP. `build` (post-MVP).

- **F407 🟡 INFECTION IS POST-MVP.** Tony, 2026-09-25: "infection can be post mvp". The mode exists in Mission Control's code (MODES row `mvp: false`, hidden from the picker; F319 (a)'s survivor-only alert stays built) but has never run a real match. Before it returns: a desk proof of its win paths (the last human, time expiry) with the chaos suite, then a bench match. `build` + `bench`.
- **F616 🟢 INFECTION: RE-CHECK THE SURVIVOR'S TIME-OUT CUE AGAINST THE NO-PROVISIONAL-WINNER RULE.** brx2 for brx4, 2026-10-25 (brx1). Under A81 a phone shows no winner until MC releases the result. One exception stays, by design (brx1 and Tony): at an infection time-out an unturned survivor's phone plays `survivors_win` from its own clock (`engine.js` `_writeTeardown`, A11.4), before the release, because the survivor's clock is real knowledge. When infection is built, re-check that cue: a late fact could show the survivor was turned earlier. `build`.

- **F409 🟡 CUSTOM GAMEPLAY PRESETS.** Tony, 2026-09-25: "post mvp we could enable some way of either loading or customizing the gameplay into presets". Today a host picks a stock mode or a saved game; gameplay rules cannot be loaded or edited as a named preset. Design first (what a preset holds beside a saved game), then build. `decision` + `build`.

  **LMS, post-MVP: two more open gaps**, noted here rather than as rows of their own:
  - the match does not end automatically when one player or team is left.
  - there is no tie rule for simultaneous deaths or for the time limit with several players alive.

- **F427 🟡 POST-MVP KOTH VARIANT: MOST HILLS HELD AT THE END.** Tony, bench part 1, 2026-09-26, close to
  Domination: several hills active at once, and the winner is whoever holds the most of them at the whistle,
  rather than KOTH's single running clock. Design later: how hold-time and hill-count interact if at all, and
  whether it needs its own scorer or a flag on the existing KOTH one. `design` (post-MVP).
- **F623 🟡 POST-MVP KOTH OPTION: A RATE-OF-FIRE BOOST FOR THE HILL HOLDER.** brx1 for Tony, 2026-10-26. In stock
  Battle Company play, the hill holder gets a faster rate of fire while in the hill, probably applied by the app.
  Tony played our KOTH on 2026-10-26 and got no boost, so our armed guns do not get it, and the sim's hill-hold
  numbers stand. Our KOTH could offer the boost as an option. Design later: the size of the boost, how the phone
  applies it (a fire-rate change on entry and on exit), and its price in the balance sim and the catalogue.
  `design` (post-MVP).

- **S60 🟡 POST-MVP MODE: GUN GAME.** Tony 2026-09-24: "game mode where every time you spawn you get a new gun. you have to get a kill with each gun to win". Each spawn arms the next gun in a set (no repeats, only the guns you still need); a kill with the current gun ticks it off; the first player to tick off the whole set wins. Design questions for later: the set (every catalogue weapon, or a host-picked list), order (fixed or random), whether a death without a kill keeps or skips the gun, and the HUD tracker. Needs no props (Tier 0): the phone writes the life's `$WEAP` at spawn. Voice line VA8O "GUN GAME!" exists. Listed in docs/game-modes.md. `design` (post-MVP).

- **S25 🟡 A SPECTATOR / BROADCAST VIEW FOR MC** ("espn quality"). Resolve the tension first — MC has been pushed toward calm and scannable; a scoreboard wants big and animated. `Live.tsx` mixes score display with END MATCH EARLY and RECALL, which must not be on a screen pointed at a room. Measure Oswald's tabular figures before animating numbers (see F115). [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) D4. `decision`. **→ 2026-09-12: v1 SHIPPED** — `#spectate` read-only route (no command bar, no control anywhere, a projector tab latches on it), big scores/clock/leaderboard/feed, rows fit the viewport at ≥ 900×500, the whole board dims behind `FROZEN · MC OFFLINE`, the result card follows the phase. The ESPN treatment (animated count-ups on the `<Num>` cells, replays of the feed) stays open here.

- **S14 🟠** **SYPHON: heal the killer, as a HUD-driven event** (Tony 2026-09-07, for a fair 2v1). The mechanic
  exists only in `modes/deathmatch.py`, the laptop-BLE CLI path, and has never run on hardware; the phone node
  and the node↔MC bundle know nothing about it, so it does not exist in a real match. **Design (agreed):** it is
  a HUD event, not an MC push. MC already tells the killer's node it scored (`feedback` `kind: "kill"`,
  `engine.js` §3.6, the same body that carries medals), so the node writes the heal to its OWN gun and animates
  it. The alternative, MC composing `$LIFE` for a remote gun over A6.4 `apply`, needs coverage at the instant of
  the kill and silently does nothing out of range. Shape: a `siphon` block in the game config compiled into the
  bundle (`{hp, armor}` + the precompiled `$LIFE` frame), so the node holds it and works offline. Guards: never
  heal a node that is not `live` and alive; `$LIFE` is additive-and-clamped so it cannot overfill; a shield grant is
  possible too (`$LIFE` fills the shield over BLE, 2026-09-11; the old "no shield, P16" guard is stale). Open sub-items: **S14.1** the Designer control + a per-team or per-player switch
  (a 2v1 wants it for the solo side only, and the config is game-wide today), **S14.2** the HUD treatment (brx-hud owns
  `app/src/hud`) — Tony 2026-09-07: **not a new screen. It rides the KILL CONFIRMED takeover as another entry in
  the medal stack, coloured differently**, so a heal reads as part of the kill it came from. It **plays a heal
  sound and the health bar animates up** — reuse the profile's existing `healed` event (presentation.py already
  defines its sound and LED per preset) rather than inventing a siphon cue, so a silenced game stays silent. The
  engine puts it on the kill moment as `siphon: {hp, armor}` beside `medals`, which is the same shape the stack
  already walks, and the health it heals is the node's own pool so the bar has something to animate to.
  **Show what was GAINED, not what was granted** (brx-led, 2026-09-07): `$LIFE` is clamped at the pool ceiling,
  so a kill at full health grants 50 and gains 0, and a screen that claims +50 there is lying. The node knows its
  own pool, so it computes `min(grant, max - current)` and the stack shows that; a gain of 0 shows nothing at all
  —
  **S14.3** prove it on hardware. `build`.

- **F95 🟡 THE LAN-COUPLED VARIANT: ROAMING HILLS — A DELIBERATE A4.8 EXCEPTION. Specified as
  `spec/utility.md` §5e; this row is the open work.** Tony's second, opt-in mode for a small field where every
  point really is on one Wi-Fi (his example: one hill in the garage, another on the porch, both on the house AP).
  ⚠ **SCOPE NARROWED 2026-09-10 by F98/§5f: points-to-win is OUT, roaming hills is all that is left.** A
  Territories station scores itself offline and reports at recap (plain §5c), so only the form of a points race
  that **ends the match early** on crossing a target needs a live sum — and **Tony has declined that form: the
  target is read at the horn.** So it is not "allowed but unbuilt"; reviving it means opening a second A4.8
  exception and saying so.
  🔴 **The exception is the headline, not a footnote.** `spec/contracts.md` §5 **[A4.8]** says *"nothing about the
  match outcome depends on coverage"*, and an MC-driven hill rotation **does** — a point out of Wi-Fi range is not
  merely invisible, it is not in the game. Fenced: only modes flagged `lan_coupled`, never F94's base mode.
  **If this is built, A4.8 gains a pointer to §5e** — an exception not written next to the rule it breaks is a bug
  waiting to be rediscovered.
  ✅ **§5e.4's LAN-loss behaviour is DECIDED (Tony, 2026-09-10), accepted exactly as proposed** and written up
  there; the rationale worth repeating is that a win computed from data we know is incomplete is not a win.
  **Open build work:** the two setup surfaces, which are part of the job and not polish — (a) MC's `SETUP:`
  `config_warnings` entry naming how many control points are linked, plus link state and attention per phone in
  the ITEMS panel (**reuse that channel, do not invent one**); and (b) the utility screen promoting its MC-link
  line to a blocking band, because the person who can fix Wi-Fi is standing in front of that phone and not in
  front of MC. Needs **F94** first, and A1/A2. `build`.

- **F98 🟢 TERRITORIES: THE MULTI-POINT MODE THAT SOLVES CAMPING BY CONSTRUCTION AND NEEDS NO LAN.** Tony's
  design, 2026-09-10, in his words: *"you tick points whether you are there or not. You turn it your colour and
  then you go find the next territory."* **Specified in full as `spec/utility.md` §5f — the rule, the linear
  scoring, the two configurable rates and the decisions below all live there; this row is the open work and the
  corrections.** §5d needs no change: it already scores OWNERSHIP rather than presence, which is why this is
  cheap.
  🔴 **It SHRINKS the A4.8 exception, and that is the load-bearing consequence.** A Territories station is its own
  scorekeeper — it decided the owner, it is on the point all match, it already persists its tally across a reboot
  — so it accrues locally and reports at recap, needing no coverage. **F95 claimed points-to-win as a second
  reason for the exception and that was over-claimed:** only the form that ENDS the match early needs a live sum.
  The exception is down to **roaming hills alone** (F95, scope narrowed).
  ⚠ **Territories does NOT work on grenades, and the reason is OBSERVATION, not memory.** A grenade holds its
  ownership unattended perfectly well (F70), but ownership travels **only over IR and only a gun receives IR**
  (**F92**), so an unattended grenade territory is **unverifiable** — a rival flips a far point and nobody learns
  until a player wanders into range (rung R: solid close in, 85 s and 145 s dropouts by ~30 ft). Eventually-
  consistent scoring is fine as flavour and unusable as a win condition. ➡ **So Territories is the strongest case
  for the phone control point (F94):** a phone station IS the observer a grenade lacks.
  ⚠ **The spec's byte-10 encoding was the STALE side, corrected 2026-09-10** — the wire is **independent flags**
  (`ADVERT_CONTROL_STATE` in the generated contract (read by `app/src/control.js`)), shipped and self-consistent, so nobody should "fix" the code toward
  the old packed-bitfield prose. **One reader rule survives from the packed draft:** `rising && falling` is
  **invalid** and a reader must fall back to neither, because packing made that contradiction unrepresentable and
  flags do not. Also corrected: byte 9 carries the **claimant** while `held` is clear, so callouts key off the
  decoded owner and never off raw byte 9.
  ⚠ **Two warnings worth keeping out of the spec's prose:** the conversion rate and the score tick are **two
  different numbers** that must stay separate in config, and **both shipped values are proposals** — Tony asked
  for a good default, not for these. And **do not cite "Halo" as one answer**: Halo 4 *Dominion* ticked per base,
  *Strongholds* is the majority threshold. The threshold was rejected for our point counts, not on merit (it needs
  THREE points to mean anything); ➡ revisit it if a three-point Territories game is ever built.
  ⬜ **The ONE item still open** (§5f.7): **scale ADVANTAGE rather than points** — holding more territories
  **shortens your respawn delay** (*Dominion*). `respawn_s` is host-driven and already the lever §4/§5d use, so it
  is buildable today with no new mechanism; it compounds board control without the score snowballing and composes
  with the linear score. Needs Tony's sign-off before anyone builds it. `build`.

- **F93 🟢 A PROXIMITY LAYER IS ALREADY ARRIVING ON EVERY PHONE AND BEING DISCARDED.** Opened 2026-09-10
  (Tony's idea, and his design call recorded below). `app/src/app.js:121` feeds **every** OBRX advert into the
  presence tracker — `presence.observe(hit.uuids, hit.rssi, …)`, low-latency scan mode, open for the whole
  match — and `Presence` decodes role, so **player** adverts land in it alongside stations. But `app.js`
  surfaces only `presence.stations()` to the engine (via `engine.setStations()`): **`presence.players()` is populated and unused.** Every
  phone therefore already knows, continuously and with no LAN: who is in range, their **player id**, their
  **team** (advert byte 9), whether they are **alive or down** (byte 10 bit 0), and a smoothed RSSI. No radio
  work is needed — this is a consumer, not plumbing.
  ⭐ **DESIGN DECISION (Tony, 2026-09-10): teammates only by default; enemies are a PERK, not baseline.**
  Enemy adverts are readable, so a baseline enemy display is a wallhack — symmetric, so not unfair, but it
  turns flanking into a solved problem and changes the game more than it improves it. As a perk it is a
  deliberate loadout cost instead: the A14 perk slot and `mc/perks.json` (7 perks today, `perk_id` +
  name/desc, policy pool in `mc/policy.py`) already carry exactly this shape, so a "motion tracker" perk is a
  registry row plus a filter, and MC's policy pool can switch it off per game.
  **What it can and cannot do, so nobody promises a radar:** ⚠ **there is NO direction.** BLE gives no bearing
  without multi-antenna AoA, so this is a proximity LIST, never a sweep. ⚠ Distance is a crude bubble, not a
  range: the bench-tuned default is **-74 dBm at high TX ≈ 10 ft** (`spec/utility.md` §3), and body blocking
  and phone orientation wreck it. ⚠ Adverts are **unauthenticated**, so a player can go dark by not
  advertising, or lie about their team — already the documented accepted tradeoff for friends on a LAN, which
  makes this fine as flavour and unusable as a competitive guarantee. ⚠ Advertising plus scanning all match
  costs battery, and Android throttles scan restarts (~5 per 30 s, which is why `app.js:148` uses 7 s / 90 s).
  **Cheapest first slice:** expose `presence.players()` in engine state, filter to own team, show "N
  teammates near" on the HUD. Related: **F92** (byte 15 is `reserved` — a spare byte in the same advert is the
  cheapest way to relay grenade-hill ownership phone to phone). ⚠ **F94 uses byte 15 of the STATION advert**
  (role 1) for a control point's net capture rate — a different record from the player advert (role 2), so the
  player-side spare byte this row wants is untouched. `build`.

- **F83 🟢 A ROTATING-HILL MODE IS BUILDABLE, AND THE GRENADE ALREADY SUPPORTS IT.** Tony's suggestion, bench
  2026-09-10 evening: `VB0Q` "Hill Moved" is a real hosted callout (confirmed by ear, rung S) that is only
  meaningful when the live point can change — several grenades set to HILL, with the node choosing which one
  is currently "hot" and reading only that beacon (or all of them and scoring the one the node has picked).
  Nothing hardware-side blocks it: each grenade beacons independently on its own `proto=15` cell, so the node
  already has one wire per point and just needs the rotation logic and the `VB0Q` transition wired to it.
  Not scoped or bench-tested; a new mode idea, not a finding. ➡ **Specified on the phone path as
  `spec/utility.md` §5e / F95**, where choosing the hot point needs a live LAN and is written up as a deliberate
  **A4.8** exception; the same rotation logic serves both sources. `build`.

- **F87 🟢 GRANT A RATE-OF-FIRE BOOST TO THE TEAM HOLDING A HILL, FROM THE NODE.** Tony's ask; designed
  2026-09-10 evening, not built. The grenade will not do it for us: holding a hill under fn 28 changes `$ALCD`
  cadence not at all (102.0 ms/round owned vs 101.6 enemy-held, control inside the measurement, bench-queue BQ-D7).
  ⚠ Hosted-only — a native game drops the BLE link, so this does not disprove a native buff. **And the firmware
  cannot be made to grant it either:** every hill word lands in the single `$SIR` cell `<15,0>`, so an
  ally-polarity grant at `$GSET` t1 = 0 would gate on the owner correctly and go **blind to enemy-held hills**
  (rejected words emit no `$HIR`, so capture detection dies), while t1 = 1 lifts the gate and the grant fires on
  ANY beacon, boosting a player standing in an ENEMY hill. **One cell cannot both read every owner and grant only
  to the owner** — so read with fn 28 at t1 = 1 and apply the boost node-side. ⚠ Whether any ally function buffs
  RoF at all is UNMEASURED (fn 31/32/34 unswept, bench-queue BQ-D6); the conflict stands either way.
  **The build:** on "my team owns it and the beacon is fresh", push the player's `$WEAP` with a reduced **t14**
  and then IMMEDIATELY `$AMMO,<slot>,<live mag>,<live reserve>,1,*` from the count `engine.js` already reads off
  `$ALCD`; reverse both on loss or staleness (≥ 2 missed beacons, ~12 s). 🔴 **The `$AMMO` restore is not
  cosmetic:** a `$WEAP` re-push resets ammo to the frame's values, so omitting it is a **free full magazine every
  time a player steps onto their own hill**, repeatable at will. Revert unconditionally on BLE reconnect (stock is
  the state you can always justify). **No boost value is proposed, and one must not be invented:** t14 is
  calibrated at ~1 ms/round (`protocol/brx-protocol.md` §6) so the arithmetic is trivial, but **the floor is
  unknown** — how low t14 can go before the firmware clamps or the IR stops keying — and a faster cadence
  interacts with the t21/t22 recoil model (F46), so a boost may cost accuracy as a side effect. **Blocked on
  `docs/bench-grenade.md` rung Z** (sweep t14 for the floor; prove the push/revert preserves ammo exactly; fire it
  off a real beacon). Design: `docs/archive/utility-roadmap.md` "Rewarding the holder". **→ 2026-09-18, a second lever:**
  V4_30 reads `$TMP` t5 as a fire-interval percentage with a 65 ms floor and no magazine reset, and the stock hill
  buff writes it; `bench-firmware-levers-2026-09-19.md` §21 traces it. `build` + `bench`.

- **F505 🟢 A VIP WHOSE RESPAWN ARRIVES IN A FLUSHED BATCH LOSES THE VIP ROLE ON THE PHONE.** brx3, 2026-10-10 (a review of the match-record refactor; pre-existing): a respawn that arrives in a flushed store-and-forward batch, after the phone was out of Wi-Fi, never re-queues the VIP role, while a live respawn does (`state.py`, A19: "a respawn clears every held role on the node; the VIP is still the VIP"). The phone may show no VIP role until the next role push. Desk-visible in `Session._store_facts` once brx3's match-record slice 3 lands; unverified on hardware. Owner brx3. `build`.

## 2. Stations, the grenade and the Stick

- **F390 🟡 MUSTER HAS NO WAY BACK TO MC EXCEPT SERIAL OR A RESTART.** Tony, sitting B, 2026-09-25, after seeing a Stick stay dropped post-match: "will I have to restart it after every match?" A MUSTER station has only `LINK RECONNECT` over serial, or a full restart, to rejoin MC once it has dropped for a match; HELD mode needs nothing. Decide: does a MUSTER Stick get an operator button, or an automatic rejoin on the next LOAD, instead of a serial-only or restart-only path? `decision`. **→ 2026-09-25, Tony: HELD is the MVP mode, MUSTER post-MVP.** Built: HELD is the boot default; a dropped MUSTER Stick rejoins at its match deadline, and three B clicks force a rejoin while unlocked (`35fd943a`). **→ Tony 2026-09-26:** row moved here; MUSTER is post-launch, and the rejoin above is already built for when it returns.

- **F408 🟡 THE EXTRACTION AND BOMB-SITE STATION KINDS.** Tony, 2026-09-25: "so mvp for utility is respawn station, pickup, hill". F405 hid `extraction` and `bomb` from every place a host assigns a station kind; the types, the code and the recap labels stay, so an old assignment still renders. They return with their modes (Extraction, S3; a bomb mode), each with a station built and benched. `build` + `bench`.

  **The station work each one still needs**, merged from the archived `archive/utility-roadmap.md`'s ordered kind list (K1 the
  control point is built, F94; K3 the powerup is built, S58, `spec/powerups.md`) before that file was archived
  2026-09-27; the wire rule for each is `spec/utility.md` §5, this is only the build task:
  - **K2 · Extraction zone.** A player carrying loot who is present at the zone channels for `channel_s`;
    leaving resets; dying drops the loot. Left to build: the station state machine (idle / channelling /
    extracted / failed, seconds left in `value`, an alarm on its own speaker), an `extracting` intent bit and
    `state().objective` on the node, the CHANNELLING bar on the HUD, and the station as the zone source in MC's
    extraction mode (today the zone is a phone/host); the loot wallet already lives in
    `mcp/brx_mcp/modes/extraction.py`. Bench gate: one phone channels, walks out, walks back; a second gun
    kills mid-channel → failed + loot dropped. Needs: K1's presence plumbing, B1 (station hears players
    reliably).
  - **K4 · Bomb site (the most moving parts).** An attacker present with the `planting` intent for `plant_s`
    plants; the site counts down `fuse_s`; a defender present with `defusing` for `defuse_s` defuses; on
    detonation every player phone within blast radius applies host-inflicted damage to its own gun. Left to
    build: the four-state station with the fuse in `value` and beeps on its speaker; intent reading (present +
    trigger held, the respawn gesture); the blast write on the node; the round-based `cs` mode in MC (win by
    detonate / defuse / elimination, sides swap). Bench gate: plant with one phone, defuse with another, let
    one detonate and read the `$HP` drop on a gun in radius against a gun outside it. Needs: K1 presence, B1,
    and a decision on blast damage (proposal: 45 HP, a kill, inside the threshold, half out to threshold −10 dB).
  - **K5 · Flag base (a new kind id, later).** CTF needs `kind 6 flag` (grab by presence + trigger, carry = a
    player intent bit, return = present at own base) and a player-advert `carrying` bit; designed in
    `game-modes.md`, not in the advert table yet. Do it after K2-K4 prove the intent-bit path.

- **F338 🟡 POST-MVP: THE GRENADE HILL AND STICK IR RECEIVE.** Tony 2026-09-24: the MVP hill is a Bluetooth control point (`station_source: "phone"`, now KOTH's stock default): a phone station today, and a StickS3 once brx4's presence-capture port is bench-proven (it needs a reflash; older Stick firmware is an IR hill); StickS3 stations are Bluetooth-only for MVP (hill, pickup, respawn), and Stick IR TRANSMIT stays. **Do not build before MVP:** new grenade-hill features (the grenade stays selectable, marked POST-MVP, and bench-proven 2026-09-10) or Stick IR receive (the onboard receiver cannot hear BRX IR; an external VS1838B on Grove G9 decodes shots, `3baec0ea`). A CONTROL station under a grenade objective raises a SETUP warning (`0c2fa27c`). The Stick's SETTINGS screen waits with it (2026-09-25): it would edit MODE, ID, GAME and TXPIN, which only the IR hill and bridge use; `station_render.h` keeps the drawing, and MC assigns the station id (A66). Bench steps for the grenade as a control point and as a respawn station: rungs N and P of [`bench-grenade.md`](bench-grenade.md). `post-MVP`
  - **Shoot-to-claim (Tony 2026-10-24: post-MVP).** When built, a station shows every decoded hit on the box itself: a white flash of about 150 ms on each word, the ring filling in the shooter's team colour (from the word's team field), a capture pulse on the claim, and optionally a speaker click (bench check: the speaker was off when RX was on G42, and it may work with RX on the Grove G10).
  - **Hardware findings (outdoor walk, log 2026-10-24).** A box receiver must face sideways, because a face-up lid window hears nothing beyond about 1 m. Its useful cone is about +-40 degrees, so a ground box needs about four side-facing receivers, one per side. `post-MVP`

- **F344 🟠 A STATION COUNTS REVIVES OFF THE PLAYER'S OWN STATE BIT, NOT RSSI, AND REVIVE COUNTING IS NOW POST-MVP.** Both sides were built: MC's fallback (`beacon.js countRevives`, near = median at or above the threshold minus 10 dB, no dwell, own team only, only after a death seen this game) and the Stick's own rule (`presence.h`), which counts a revive on the rising edge of player state bit 6 `PLAYER_REVIVED`, no RSSI, tagged with the reviving station's id (needed because the Stick hears phones 20-30 dB weaker than phones hear it). The phone half that sets bit 6 is built but PARKED on `origin/revive-bit` (06c83219): Tony, 2026-09-24/25, "let's remove the revive count for now and we can add those post mvp." `REVIVE_FEEDBACK_ENABLED` is off by default, so a respawn Stick today only advertises; nothing here is live until revive counting returns post-MVP. `post-MVP`.

- **H7 🟡** M5StickS3 station: station hardware on order (quantities and date live in `hardware/inventory.md`, not here);
  firmware `hardware/m5sticks3/`. Gates: (1) a `proto=15 mag=8` grenade beacon decoded on G42 over RMT with the speaker
  amp off; (2) a HUD phone sees the Stick's kind-5 advert carrying that owner; (3) Grove-emitter range walk against the
  bare-LED cliff (8 to 10 ft). Ring + power bank are planned, not ordered. **→ 2026-09-23:** first bring-up on a real
  Stick (`docs/bench-sticks3-2026-09-23.md`). Gate 0 toolchain PASS, gate 1 flash/boot/serial PASS, gate 3 BLE advert
  PASS (byte order now confirmed), gate 2 IR receive FAIL, gate 4 IR transmit HALF PASS (transmit works, receiver
  does not re-arm), gates 5 and 6 NOT RUN. Next: F314, then rerun gates 2, 4, 5. `hardware`.

- **F314 🟠 THE STICKS3'S ONBOARD IR RECEIVER CANNOT DECODE A GUN SHOT; AN EXTERNAL ONE CAN.** Root cause found (2026-09-24): the onboard receiver (G42) decodes an ordinary TV remote fine, so its optics and RMT path are sound, but it does not pick up BRX-style IR, gun or emitter, at any distance tried; M5's own docs and a matching forum report agree the hardware is the limit, not the firmware or the gun's carrier. Workaround proven: an external VS1838B wired to the Stick's Grove G9 with an internal pull-up (`RXPIN 9`, `3baec0ea`) decoded 3 of 3 real gun shots at 1 m as whole 25-bit words, sharing power with another receiver already on the bench. Remaining: build the standalone wiring (the VS1838B powered from its own Grove pin, not shared) and run a HILL capture test with real shots on a standalone Stick. Keep this row open until that test passes. The steps, with the U002 in place of the VS1838B: [`bench-sticks3-2026-09-23.md`](bench-sticks3-2026-09-23.md) → *Stick infrared receive*. `bench`.

- **F312 🟠 WITH FRIENDLY FIRE OFF, THE TEAM THAT TAKES A GRENADE HILL MAY NEVER HEAR ITS OWN CAPTURE.** Filed 2026-09-23 (S57 objective callouts, a code reading, not a bench result). MC compiles friendly fire off for every mode but FFA (`compile.py`), and a fn-28 row drops a word whose team is the receiver's own (bench-confirmed). The grenade's capture word (magnitude 50) and its beacons (8) carry the NEW owner's team, so the capturing team's guns may drop them: no HILL CAPTURED for the winners, while the losers hear HILL LOST. A relay would break Tony's rule (one word per event, from the device where it happened). Do: bench-2026-09-24 Block 7 step 8 confirms it; if it holds, find a `<15,0>` function that registers regardless of team (step 3's fn 34 is the first candidate) and ship that row. **Built behind the gate (2026-09-23, brx3, `4890c0f9`):** `compile.CAPTURE_ROWS` holds the bench-known frames (fn 28 shipped; fn 34 = step 3's `$SIR,15,0,,34,,,,,*`), and MC ships fn 34 in every live table only when started with `--bench-capture-row 34` (a banner; the head stays the spawn-protected fn-28 twin). Every take carries it, the class-sound takes included, and a guard refuses a bundle whose takes name another `<15,0>` row. Once step 8 confirms the problem and that fn 34 leaves the capturer's pool alone, shipping it is `CAPTURE_ROW_DEFAULT = 34`, flipping the test that pins 28, and updating the text that names fn 28 (contracts A54, `modes/hillbeacon.py`, `modes/base.py`). `bench`.

- **F70 🟠 KING OF THE HILL IS A NATIVE PRIMITIVE, AND A HOSTED GAME CAN NOW READ IT.** Bench
  2026-09-10. **The wire is documented once, in
  [`protocol/brx-ir-protocol.md`](../protocol/brx-ir-protocol.md) §"The grenade beacon"** — beacon,
  capture pair, `mag=50`/`mag=53` semantics, ship-fn-28-not-24, polarity. Do not restate it here or anywhere
  else; this row is the OPEN work and the design consequences only. Reading it in one of our games is
  **done**: the compiled `$SIR` proto-15 row plus the phone-side parse (**F72**, both closed 2026-09-10).
  ✅ **SETTLED: CAPTURE IS CHARGE, ANY WEAPON CAN TAKE A POINT, AND THE ATTACKER WINS TIES.** The
  extra-headset-word hypothesis is **DEAD** — a re-armed gun emptied an AR magazine into a point another team
  held and took it on the 13th round, with no `t1=2` block involved. This matches `reference/grenade.md`'s
  prior hardware-confirmed charge mechanic and Tony's own native play, where every player captures regardless
  of weapon. **Two readings are RETRACTED and must not be repeated:** that an owned hill cannot be retaken at
  all, and that capture requires the extra-headset word. Two variables differed in the run that suggested
  otherwise (one shotgun word at 70 vs four AR rounds at 36) and the wrong one was picked, for the third time
  in one session. A third is retracted too: an earlier capture labelled "hill-neutral" reading `team=1` was a
  hill already OWNED by blue, so **any inference from "neutral = team 1" is void** (neutral is team 2).
  🟠 **WHAT THE CHARGE IS PRICED IN IS NOT SETTLED, and rung X is the trial that settles it.**
  Downgraded ✅ → 🟡 → 🟠 across two review passes, and the second downgrade is the damning one.
  ⚠️ **The discriminating trial changed TWO variables.** The shotgun's `mag=70` is its `t12`
  **extraHeadsetDamage** — an extra-headset word from a `t1=2` weapon — so "5 AR rounds (45) lost to one
  shotgun shell (70)" varied magnitude AND weapon-block together. It cannot separate *"magnitude is the
  currency"* from *"an extra-headset word captures out of proportion"*: **the very hypothesis the paragraph
  above declares dead**, and the fourth two-variable comparison in one session. The AR magdump kills "capture
  REQUIRES an extra-headset word"; it does NOT establish the exchange. ⚠️ **"Linear" is a word I should not
  have used**: 1:1 rests on **two points**, and two points define a line by construction, not by measurement.
  Nothing separates 1:1-linear from any curve through (1,1) and (5,5) — seed 20 and see whether it still costs
  20 before anyone builds an economy on a rate. The DIRECTION (more charge in costs more to take back) is
  solid.
  | seeded | contested with | totals | result |
  |---|---|---|---|
  | 1 AR (9) | 1 AR | 9 v 9 | flipped |
  | 5 AR (45) | 5 AR | 45 v 45 | flipped on the 5th |
  | 5 AR (45) | **1 shotgun (70)** | 45 v **70** | **flipped on one shell** |
  ⚠️ **Not "the higher total owns the point" — that table falsifies it.** Both AR flips landed at EXACT
  EQUALITY and a strict *higher* rule predicts neither; the only strictly-greater run is the confounded one.
  What is measured is **`attacker >= defender` flips**. Whether a strict majority is ever required is untested.
  ⚠ **Max charge is unmeasured** (rung M): does a hill cap, and how long does a full one take to build?
  **The clean experiment nobody has run (rung X): a HIGH-MAGNITUDE word from a non-`t1=2` weapon** — boost an
  AR's `$WEAP` t5 to ~70 and fire it into a hill seeded with 45. Until it runs, **F76**'s contradicting
  per-weapon round counts have a candidate resolution nobody has ruled out: the counts could be right for
  ordinary rounds while the three extra-headset weapons capture disproportionately — which is the same shape as
  `reference/grenade.md`'s *"a thrown grenade blast instantly captures 100%"*.
  **If magnitude does win, the design consequence is a good one:** a weapon's capture power EQUALS its damage
  automatically, so a shotgun or rocket seizes a point in one hit, a rifleman needs a burst, and a defended
  point costs an attacker what the defender invested — a coherent objective economy falling out of the weapon
  balance we already tune, with no separate capture stat and no host rules. **Do not build that economy yet.**
  **Node work still open here:** track the owner, drive the scoring, and pick the `$SIR` row's `<soundID>`
  deliberately (moot on fn 28, which ignores it — rung Y). Cross-refs: **F88** no beacon carries a station id ·
  **F82** no tid 2 · **F91** (closed 2026-09-11, retired: the chip damage was fn 24 manufacturing ticks inside
  the gun, not a wire word) · **F87** the rate-of-fire boost. `build`.

- **F82 🟡 NOBODY MAY BE ON TEAM 2 IN A HILL MODE — the GUARD has shipped; the HARDWARE claim is still
  untested.** Found in review 2026-09-10, falls straight out of F70. **A neutral hill broadcasts team 2.** The
  firmware's polarity gate compares that against the receiving gun's own `$TID`, so a roster containing team 2
  should read every NEUTRAL point as its OWN: those players go deaf to neutral hills under an enemy-only row,
  and the `proto=0` damage word that punishes intruders cannot land on them — team 2 gets free run of every
  uncaptured point while everyone else is contested.
  ✅ **The headline "and nothing in MC stops it" is no longer true, and is corrected here.** Three independent
  refusals ship: `mc/state.py`'s validate refuses a hill config that contains tid 2 *at all*, roster or not
  (`NEUTRAL_TEAM` imported from `hillbeacon.py` so one constant drives both), `DominationEngine.add_player`
  refuses the player, and `assign_teams` defaults domination/koth to 1/3. Pinned by `test_hillbeacon.py`
  §9 **with a control** — the identical config on tid 3 raises nothing, and tdm on tid 2 raises nothing, so the
  guard is reading the tid and the mode rather than always firing.
  ⚠ **What is still open is the measurement.** The consequence above is PREDICTED from the polarity rule plus
  "neutral = team 2" — both measured — and has never been observed directly. Rung **D** (two guns, opposing
  teams, one carrying the row) would show it. Downgraded from 🔴 because nothing can reach the hazard
  through MC any more; keep the rung, because a guard built on an unobserved mechanism is worth confirming.
  Cross-ref **F97** (this is what caps an FFA hill at three players). `bench`.

- **F88 🟡 THE HILL BRIDGE DRIVES ONE POINT ONLY, SO MULTI-POINT DOMINATION IS STILL BLOCKED.** Opened
  2026-09-10 alongside the KotH build. A grenade beacon carries **no station id** — `$HIR,<sensor>,15,0,
  <owner>,<mode>,0,0` says who owns *a* point and which MODE it is, and nothing distinguishes one grenade
  from another. So `hillbeacon.py` drives `sites[0]` and KotH (one point) works, while **Domination with 2+
  points cannot be built on grenades at all**: two hills in range are indistinguishable, and their beacons
  would fight over the same site. Domination needs either a station source that names its point, or a way to
  tell grenades apart on the wire that we have not found. ➡ **The station source is specified: `spec/utility.md`
  §5d / F94.** A phone control point's advert carries its station id in bytes 6-7, so several of them are
  distinguishable by construction, which is the thing a grenade can never be. ⚠ Do not "fix" this by inferring identity from
  timing or magnitude — magnitude is the MODE (8 hill, 6 respawn) and the period is fixed at 5 s, so neither
  carries identity. `build` + `bench` (is there ANY per-device field? check a two-grenade capture).

- **F89 🟢 THE STATION `$CAPTURE` PATH CANNOT HAND A POINT TO TEAM 0.** `objectives.py`'s `_team()` treats a
  zero team as malformed, which is correct for the station path it was written for but means an explicit
  `config.teams` override putting a player on tid 0 in `domination`/`cs`/`ctf` silently cannot score. **Not a
  live bug and deliberately not fixed:** `assign_teams` never returns 0 for **domination / cs / ctf**
  (domination/koth alternate 1/3, infection/survival 1/2, else 1/2), so tid 0 is reachable there only by hand.
  ⚠ **Corrected 2026-09-11: the parenthetical used to say "ffa/extraction use `i+1`", and that is no longer
  true** — F96's fix made FFA/extraction **0-based**, so the first gun really does get tid 0. That path does not
  go through `_team()` and the conclusion is unchanged, but the sentence was evidence for a claim it no longer
  supports.
  ⚠ **Corrected 2026-09-10: the second reason this row gave has expired.** It said MC's `MODES` catalogue does
  not list domination/koth/ctf/cs at all — **`koth` is in the catalogue now** (it shipped with the hill bridge),
  so the mode IS selectable by an operator and `assign_teams` is the only thing keeping tid 0 out of it. The
  conclusion still holds; it now rests on one leg instead of two. Recorded so nobody "fixes" it later
  assuming it is reachable by default — and so nobody routes BEACONS through `_team()`, which WOULD break:
  a beacon's team 0 is genuinely red, bench-captured 2026-09-10 taking a blue-held hill. `build`.

- **F99 🟢 AN M5STACK STATION IS THE IR↔BLE BRIDGE.** ⚠ **2026-09-18: (a) below is stale.** `$LIFE` fills the
  shield over BLE (2026-09-11, F109), so a station is no longer the only way to grant a shield; (b) stands. Tony's
  idea 2026-09-10, and it is the piece that makes the grenades genuinely useful inside Open BRX rather than a
  parallel toy. `hardware/brx-companion-spec.md` already names the **M5StickC Plus2 (~$20)** as the closest
  off-the-shelf ESP32 — rugged case, battery, buttons, screen, LED and **IR TX** — with a Grove **IR RX**
  (~$5) and a battery base (~$10) making a pocketable unit at ~$30-35 with **no fabrication**. Two capability
  unlocks a phone can never have:
  **(a) IT CAN GRANT A SHIELD.** `spec/utility.md` §5's powerup row names the limit: everything else a powerup
  gives rides BLE (`$LIFE` armor/HP, `$WEAP`+`$AMMO`, ammo) but **shields are "IR fn-11 only"**, so no phone
  can ever grant one. F60/P16: **"nothing shield-shaped has EVER been on a gun"**, which is why the teal shield
  bar and A16.5's handover remain unverifiable. An M5Stack emitting an fn-11 word would be the first thing in
  this project to put a shield on a gun. ⚠ The emit side is already proven — our ESP32 rig has had synthetic
  IR words accepted by a stock tagger — so this is packaging, not research.
  **(b) IT CLOSES F92, WHICH UNBLOCKS THE WHOLE GRENADE-PLUS-PHONE DESIGN.** A utility phone has no IR
  receiver, so a grenade's ownership is invisible to the BLE world and a phone station cannot learn who holds a
  hill. An M5Stack with IR RX hears the beacon and re-broadcasts the owner in a BLE advert:
  `grenade --IR--> M5Stack --BLE--> phone stations + every player's phone`. That makes Tony's coupling work
  (hold the hill, get faster respawns) with **no LAN and no MC**, and it gives a grenade hill a station id it
  otherwise cannot have — which is the F88 wall. Plan: one M5Stack per grenade as a bridge, plus spares as
  powerups. ⚠ Do NOT confuse this with running the app on one: `app/` is a Capacitor web app and an ESP32 has
  no WebView, so the logic is a C++ reimplementation under `firmware/`, and it becomes a **THIRD** engine to
  keep in sync with `engine.js` and `stage.py` — the repo's highest-yield bug class (7 of 9 defects in one
  night). Keep the bridge DUMB: hear IR, republish, no game rules. `build` + `hardware`.

- **F100 🟢 A WEARABLE POWERUP, AND DEATH MAKES YOU DROP IT — ENFORCED BY RADIO, NOT BY HONOUR.** Tony's
  design 2026-09-10: clip an M5Stack (or any station-role device) to a physical prop such as a mask. **Wear
  the mask and you get faster rate of fire; die wearing it and you cannot respawn until you physically leave
  its range** — you have to put it down and walk away. His words: *"could enforce it with technology"*, and
  that is the appeal: the rule is not a convention players agree to honour, it is a radio condition the node
  checks. It also creates a real risk/reward loop: the buff is strongest for whoever is pushing, and dying
  with it hands the enemy a chance to take it.
  **Everything needed already exists.** Presence is a smoothed-RSSI bubble with a dwell (bench-tuned -74 dBm
  at high TX, 0.8 s, ~10 ft), the phone already reads station adverts, `respawn_s` and `$SPAWN` are
  host-driven so the phone can simply decline to respawn, and the RoF lever is `$WEAP` **t14** in ms/round
  (bench-calibrated: t14 = 100 gave 101.6-102.0 ms/round), so a buff is a lower t14. ⚠ A `$WEAP` re-push
  **resets ammo**, so applying or removing the buff must re-send `$AMMO` with the live count or it is a free
  reload exploit (see F87).
  **Design questions to settle before building, none of them blockers:**
  (1) **A new kind, or a powerup variant?** Every existing kind is a PLACED item; this one MOVES with a
  player, and `kind 2 powerup` is specced as "ready or depleted + cooldown", not a persistent worn buff.
  (2) **Who gets the buff when two players are near it?** The advert cannot say who is carrying it, only who
  is nearby. Nearest by RSSI is the obvious rule and RSSI is a poor judge of that.
  (3) 🔴 **The blocked-respawn rule is griefable and the grief is interesting**: a teammate who picks the mask
  up and stands over your body keeps you dead. Decide whether that is a bug or a tactic.
  (4) **The bubble is not a boundary.** No direction, ~10 ft nominal, wrecked by body blocking and
  orientation, so "I dropped it" may read as 8 ft one moment and 15 ft the next. A dwell on the LEAVE
  transition matters as much as on the enter.
  (5) **Self-declared presence.** Adverts are unauthenticated, so a player could claim proximity they do not
  have. Accepted tradeoff for friends on a LAN, but a persistent RoF buff is a stronger temptation than a
  respawn, so say so out loud rather than discovering it. `build` + a design pass.

- **B8 🟡** grenade STATE app: a live Hill/Respawn display from the passthrough row (`$SIR,15,0,,28`, fn 28 since 2026-09-10, + FF on → `$HIR,0,15,…`).
  Objective modes are button-locked on the grenade (G8), so this is display only. `build`.

- **G3 🟡** capture Callsign configuring a grenade → the exact `$GREN`. `capture`. **G4 🟢** grenade `.bin` flashing: no
  known method (USB-C is power-only, G7). **G9 🟠** CTF flag team assignment (a white grenade shot by team 1 turned red;
  likely `$GREN channel`; pull Jay's CTF videos). **G10 🟡** `$GREN` blast type on a paired thrown grenade. `grenade`.

- **Grenade captures still to do:** Hill / Assault / CTF / Frag beacons (`bench-grenade.md` steps 1, 5, 6); a BLE scan
  with the grenade on; the receiver on a HEADSET for the three unexplained emissions (proto-15 killer-id word on death,
  three self-hits after the button word with FF on, short bursts on dead-trigger pulls). `grenade`.

- **F75 🟡 Does a NON-capturing hit on a grenade emit anything? (native says "contested"; our wire says nothing.)**
  Checked 2026-09-10 across four runs where a hill was shot and did NOT change hands (single rounds into a
  45-charge hill; one shotgun shell): **the only protocol-15 traffic is the ordinary `mag=8` beacon.** The grenade
  announces CAPTURES (`mag=50`), not hits. But native play says **"control point contested"** when you shoot an
  enemy-held point without taking it (Tony), so either the native gun INFERS it the same way we would have to, or
  there is a word we have not captured. **Why it matters:** a hosted "contested" callout must otherwise be
  inferred from *I fired* + *enemy hill in range* + *no capture word followed*, and that cannot tell a hit from a
  miss — firing past the grenade while standing in an enemy hill would produce a false callout. **Probe:** in a
  NATIVE game, stand in an enemy-held hill and deliberately MISS the grenade. If it still says "contested",
  native is inferring too and we lose nothing. If it stays silent, the grenade emits a hit word and board A should
  be pointed at it during a deliberate near-miss to catch it. `grenade`.

- **F76 🟡 The reference page's per-weapon capture counts contradict the bench.** `reference/grenade.md`'s King
  of the Hill section says retaking costs *"at least as many ROUNDS back into it (2-3 rounds to 2-3 magazines
  depending on weapon; ~4 on an MG, ~10-12 on a shotgun)"*, and that section is labelled hardware-confirmed
  (exp-log #37). **The 2026-09-10 bench measured the currency as MAGNITUDE** (F70): seeded 1 AR round → retaken
  with 1; seeded 5 → retaken with 5; seeded 5 (45) → retaken by ONE shotgun shell (70). Under magnitude a shotgun
  is among the FASTEST capturers; that figure makes it the slowest. **Both cannot be right.** Candidates: the
  per-weapon counts came from video rather than the bench; or they describe a FULL hill, where a slow-firing
  weapon takes longer in wall-clock even at high magnitude per round; or magnitude is not the whole story and
  something weapon-specific also matters. Probe: fill a hill to max from one team, then time and count a retake
  with an AR versus a shotgun. Until then the reference page says "do not use the per-weapon counts" — the
  magnitude result has the stronger method (single-variable, `$ALCD`-verified, one round per beacon). `grenade`.

- **S49 🟡 A PORTABLE IR RECEIVER, SO ONE PERSON CAN MEASURE RANGE.** Tony 2026-09-17, after the garden run needed two guns, a MacBook and a full walk per value: put the receive side on an **M5StickS3** (2 ordered, due the week of 2026-09-22, `m5sticks3` prototype work) so a receiver can be staked out in the field with no laptop, no victim gun and no BLE. Shape: a receive-and-log sketch that counts decoded words, shows a running total on the screen and keeps a timestamped log; **several Sticks at once** (for example 25 m, 50 m, 100 m) turn a range ladder into one group of shots per value instead of a walk per value; one Stick at a fixed short distance is the per-pass control. Constraint already known: the Stick's IR receive is RMT-only with the speaker off. Also gives the indoor attenuator ladder (layers over the dome standing in for distance) on the same instrument, which is how the `t2` transition band (13-26) gets mapped without pacing 200 m. Shade every receiver (the 2026-09-17 sun confound) and drop the first two shots of each group (the weak-first-pulls finding). Serves Q15, F231 and S48. `hardware` + `build`.

- **B4 🟠** BRX Utility Box: emit is hardware-proven (2026-08-26); build is packaging (`hardware/brx-station-spec.md`).
  A respawn station for *hosted* games is B23; for native games it is one word (see `reference/grenade.md`). `build`.

- **S36 🟡 UTILITY LEFTOVERS cut from the roadmap's status table 2026-09-12** (check each against F106/S5 before working): ITEMS-panel assignments do not survive an MC restart; the phone utility screen does not render `valid_ids`; B1's two-phone soak (2ea100d) has not been run; the A6 recap stations row (revives per station vs the station's own count) is unbuilt. `build` · `bench`.

- **P15 🟡** phone-as-station limits: which `$PLAY` id is a field-wide alarm (candidates from F44's failed shield-hum shortlist, 2026-09-11: N71/N72, both read as "security alert"/"very annoying security alarm" — promising for THIS use even though they failed as a shield loop); max simultaneous BLE links an Android phone holds. `ears` + `space`.

- **F373 🟡 LIVE RANGE CALIBRATION ON A UTILITY PHONE.** Tony 2026-09-25, post-MVP. A calibration screen on the utility phone lists every player phone it hears in range, each with its live RSSI. A slider sets the range threshold. While the host moves the slider, each player's HUD shows IN RANGE or OUT OF RANGE live, so players walk and feel the edge. A save button stores the threshold as the utility's default and syncs it to MC (A67's range-edit sync, F365, already carries it). Design notes: the UTILITY measures the player's advert, not the reverse, because the utility applies the threshold and devices transmit at different powers. Phone models transmit at different strengths, so a range tuned with one phone differs slightly for another (the fixed -70 has the same issue today). Tony rejected the earlier version (a player sets the range from the HUD debug menu) in favour of this one. `build`.

- **F431 🟢 `station_action`'S PROVISIONAL SHAPE.** Moved 2026-09-27 (doc-rot pass) out of `hardware/m5sticks3/README.md`'s old *Open questions* section. The `station_action` wire (RESET, CLAIM's "taken" report) is proposed to brx5, not a signed-off contract (`build_station_action_body` in `station_ui.h`, `mcBuildStationActionTaken` in `mc_link_glue.h`), though MC has accepted it since A56 (`c60b5cc6`) with no trouble; A56 is still PROPOSED in `spec/contracts.md`. **→ 2026-10-03, moved from FOLLOWUPS.md:** part 1 (the operator screen's legibility) closed: `paintOperator()` no longer exists, and Tony walked every Stick screen (F333). This part does not block MVP. Fold it into an A56 sign-off. `build`.

## 3. Weapons, perks and balance

- **F712 🟡 THE BREACHER IS DISABLED UNTIL A REAL GUN FIRES IT THROUGH OUR STACK.** brx-weapons-gate 2026-12-20 (Tony: disable every weapon we have not tested). No bench or field run fired the Breacher from an MC or phone frame (evidence table: [`experiment-log/2026-12.md`](experiment-log/2026-12.md), 2026-12-20). Its row is `hidden`; the firmware emulator fired the compiled frame (5 of 5 pulls, one round each, magazine 40 to 35). Bench step, about 10 minutes, two guns: in KIT, Tony takes the Assault Rifle + Breacher with the row unhidden on a bench MC; the target plays Standard health (45 health, 70 armour). Predicted: each hit takes 9 armour and no health, so 8 hits leave armour 0 and health 45; the 40-round magazine counts down one a pull at 110 ms; a teammate hit adds armour. Also run F701's FFA hit. Pass: remove `hidden`/`hidden_why` from the `stripper` row and add its evidence to `ENABLED` in `mcp/tests/test_disabled_weapons.py`. **→ 2026-12-21, Tony: the Breacher is not MVP. It stays hidden, and a saved secondary that named only it turns off (`pieces._drop_retired`). Moved from FOLLOWUPS.**
- **F701 🟡 THE BREACHER GRANTS ARMOUR TO A TEAMMATE, AND TO ANYONE IN A ONE-TEAM FFA.** brx-chaos-10p 2026-12-08, from the kit chaos model (`chaos/kit.py`). The Breacher's word is `$SIR` fn 20, which the gun applies as an armour GRANT from its own team (protocol §3, the "Add armor" row). FFA plays as one team with friendly fire on (`team_damage_on`), so in FFA every Breacher hit adds up to 9 armour (to the cap) to its victim, and in a team mode a Breacher hit on a teammate does the same. The chaos explore showed both (`ffa-14p-kits` seed 1017, `tdm-10v6-kits` seed 1097, before the oracle learned the polarity). What the gun does under `$GSET` t1 = 1 is unmeasured: the 2026-09-18 bench measured fn 20 with friendly fire off only. Separately, the FakeTagger does not model the measured enemy-side strip (armour only, inert at 0), so the fake and the chaos oracle give 0 for an enemy Breacher hit. To do: bench one Breacher hit in FFA (friendly fire on) on a gun with armour below its cap; then drop the Breacher from FFA kits or remap its row there, and teach `fake.py` the enemy-side strip. **→ 2026-12-21, Tony: the Breacher is not MVP. It stays hidden, and a saved secondary that named only it turns off (`pieces._drop_retired`). Moved from FOLLOWUPS.**

- **F656 🟡** Mark perk (Tony's idea, game 2026-11-01). A hit makes the victim's headset flash for a while, so the shooter's team can see where the victim is. `decision`.

- **F412 🟡 A MELEE PRESET: SWITCH MELEE OFF, OR CHANGE ITS DAMAGE.** Tony 2026-09-26: "We could have a toggle which disables melee or adjusts damage but thats postmvp. Could create preset and select it in play." For MVP, melee is always on in every game: a gyro swing only (slot 4, `$BMAP` button 8), never on the trigger, never a weapon pick (`compile.py` always resolves the hidden `melee` row into slot 4). Post-launch: a BUILD preset piece that turns melee off or sets its damage, picked in PLAY like any other preset. `build`.

- **F607 🟡 REBUILD THE FIELD MODEL'S CONTACTS** brx2, 2026-10-25 (Astra sim review #4, brx1). Field encounters are independent attack timers: a victim is never alerted by incoming fire, and each side draws its own contact length and range. A shared pair-contact model is one to two days and moves every field and team number. Until then the phase C team tables carry a caveat. **Tony, 2026-10-27: post-MVP.** The phase C team tables keep the caveat until the rebuild. `build`.

- **S50 🟠 THE PERKS ARE NOT A CHOICE: BODY ARMOR IS A STRAIGHT UPGRADE.** Tony 2026-09-17: "body armor might be broken. we need rock paper scissors in those selections not an obvious OP". `body_armor` adds **+50 armour on a 115 pool, +43% effective health, at no cost**: an Assault Rifle needs 19 hits instead of 13. Every other perk buys convenience (`extended_mags` x2 magazine and reserve, `quick_hands` x0.5 reload, `quick_switch` x0.5 swap, `easy_reload` ALT-to-reload and no second weapon). Reserve ammo is nearly free in play (a respawn refills the kit, F225-era finding), so `extended_mags` is worth less than it looks. Do: (a) compute effective health and hits-to-kill per perk per weapon at each health preset, including the Shields preset where armour sits beside a regenerating shield; (b) convert the convenience perks into seconds saved per fight and compare them with the hits Body Armor absorbs; (c) read real pick rates from the match store if any exist; (d) propose a cost for every perk so the set trades off (for example Body Armor paying in swap or reload time, or being weaker where a shield already regenerates). (e) **Research how other shooters build perk sets** (Call of Duty perk tiers and Specialist, Halo equipment and armour abilities, Valorant abilities, Apex legends' passives, Battlefield gadgets) and **propose NEW perks that need nothing but what we already control**: `$WEAP` tokens per player (damage, cycle, magazine, reload, swap, accuracy ceiling and floor, muzzle flash and loudness `t25`/`t26`, heat), `$PSET` pools, the `$SIR` table (heal, armour, shield, armour-piercing, dual-polarity rows), node-written `$LIFE` grants, and HUD-only logic on the phone (the node already sees every hit with its SENSOR and shooter id, every shot, the BLE presence list of nearby players with team and alive state, stations, and the match feed). Examples worth costing: a suppressor perk that buys `t25`/`t26` quiet on any weapon; a motion-tracker perk reading the presence list (F93, already decided as a perk not a baseline); a "threat direction" HUD cue from the `$HIR` sensor field; faster shield regen or a spawn overshield in the Shields preset (`$LIFE`); an accuracy boost after a kill; a heavy-barrel trade of damage for cadence; a medic row from the `$SIR` heal functions (`med_kit` is already catalogued and hidden). Each proposal states its cost, so the set stays rock, paper, scissors. **`easy_reload` is OUT of that comparison: it is ACCESSIBILITY, not balance** (Tony 2026-09-17: "my daughter cant reload the brx normally"). Today it sits in the perk slot and costs the player a second weapon (the ALT button), so a child who needs it pays twice. Proposal: move it beside the per-player pool handicap (`loadout.overrides`) as a per-player accessibility setting the host sets once, so it never competes with a balance perk; keep the "no second weapon" rule and the two-tap warning, since that is a hardware fact. **Keep the two accessibility switches INDEPENDENT** (Tony 2026-09-17): a child gets Easy Reload AND a bigger pool, while a left-handed player, for whom the lever is awkward, gets Easy Reload and NO extra armour. So the per-player block is `{easy_reload, max_hp, max_armor}` with each part optional, not one bundled "kid" toggle; the game-wide `kid_mode` in `gameconfig.py` (health floors, friendly fire off) stays a separate thing. **→ 2026-09-17 night, decided with Tony:** Body Armor drops **+50 → +25** (about 20% of the pool, so it scales with the health preset), and in the Shields preset it must grant SHIELD, never an armour layer the preset was designed without (`armed_armor()` is preset-blind today, and a Body Armor pick there would take the pool 150 → 200). Every perk gains a cost on the lever its opposite buys. **Armour Piercing** joins as the counter-pick, but at about **60% less damage**, not 20%: bypassing armour leaves only the 45 HP pool, so at -20% an AP rifle kills in 7 hits instead of 13 and is simply the best gun in the game; at -60% it matches a normal rifle against a bare target and beats armour and shields, which is the counter role. **Motion Tracker** is buildable today from the presence list the phones already receive (F93), as a proximity LIST with no bearing, unauthenticated, about a 10 ft bubble. The slot may hold more than four perks. **A health pack (Tony's idea, 2026-09-17): heal once per life**, node-written `$LIFE` grant (the shield bench proved grants of 10 to 30 land and the gun clamps at the pool ceiling), triggered from the HUD, with the heal ticking over a second or two and CANCELLING if a hit lands, so it cannot be used mid-duel; it pairs with the Shields preset, where HP never regenerates. **Three more of Tony's, 2026-09-17 night.** (a) **Heal a teammate with the second weapon**: buildable today with no host logic, because the `$SIR` dual-polarity rows heal an ally and damage an enemy with the same emitted word, and the firmware gates support functions to a same-team source (`ir-effects-design.md` §6.3; the hidden `med_kit` row is the placeholder). Shape: a slot-2 weapon whose `<t3,t4>` key maps to a heal function, one heal per few seconds, and the healer gives up a real backup weapon to carry it. (b) **Bubble shield**: a temporary shield, now that the 2026-09-17 bench proved `$LIFE` shield grants and the clamp; the node grants a block, starts a timer, and takes it back with a negative grant when it expires, with the recharge cue, the hum and "Shields Online" already ear-picked (S45). Decide whether it protects only the carrier or anyone standing in a station's area. (c) **The EMP grenade is still the one we cannot build**: no `$SIR` function has produced a stun, `$STUN` over BLE is a no-op, and fn 23 (silences the gun and forces accuracy to 0 for 6 to 8 s) is the closest primitive; the live lead is still to capture the native Sentinel EMP ability (U11'). (d) **Stim pack** (Tony, 2026-09-17 night): spend health, gain rate of fire and damage for a few seconds. It uses only levers the same day's bench proved: a NEGATIVE `$LIFE` takes the HP at once, a mid-match `$WEAP` raises `t5` and lowers `t14` (30 to 90 ms to apply) with the `$AMMO` restore, and the timer writes the frame back. It is a genuine trade rather than a buff, and it stacks badly with the Shields preset on purpose (HP never regenerates there), so it wants a per-preset cost. Two traps to design against: the revert must obey S42's writer guards, because a revert racing a reload is the one case the bench could not place; and a player who stims at low HP can kill themselves, so the node must refuse the spend below a floor. Two idea sources for the next pass, both running 2026-09-17 night: a catalogue of 60 to 80 perk mechanics from other shooters, and an exhaustive map of every lever our hardware actually gives us. **→ 2026-09-17 night, catalogued in [`perk-design.md`](perk-design.md)**: the rules a perk has to obey here, a core set of SEVEN (Body Armor at +25 and preset-aware, Armour Piercing at about -60% damage, Quick Hands, Extended Mags, Quick Switch, Motion Tracker, Second Wind; Quick Hands and Quick Switch merged into Fast Hands on 2026-10-25), the next wave with the one thing each waits on, and every rejected idea with its reason. The research sweep and the lever survey are folded into its §6, so the idea pool is durable and this row no longer has to carry it. Depends on the arsenal numbers landing first (S28/S43). **→ 2026-09-17 night, compile-time half BUILT** (`mcp/brx_mcp/mc/compile.py`, `perks.json`, `perks.py`, `policy.py`, `state.py`, `types.py`, `gameconfig.py`, `hitaudio.py`): the seven-perk set at the decided numbers (Body Armor +25 armour/×1.25 reload, preset-aware — a base-armour-0 game grants SHIELD via a new `armed_shield()`; Extended Mags ×2 ammo/×1.3 switch; Quick Hands ×0.5 reload/×0.8 ammo; Quick Switch ×0.5 switch/-20 armour, `armed_armor()` now floors at 0; Armour Piercing's primary-only `$SIR` rekey onto a new permanent `<4,0>` fn-2 cell at a 60% damage cut, refused on a charge weapon or a non-plain-damage cell, `assert_armor_piercing_armed` guards a missing row; Motion Tracker/Second Wind catalogued with no compile-time lever); `perk_effects` on `FrameBundle` and `State`, resolved from the compiled frame by one shared `Compiler.perk_effects_resolved()`; Easy Reload moved to `loadout.overrides.easy_reload`, independent of `max_hp`/`max_armor`, the ALT-button/chain-reload refusal moved with it. `npm run test:all -- --ui` is green except `app/src/hud` (owned by the HUD session): the PERK tab's row count, the two-line summary a two-effect perk now needs, and the retired Easy-Reload-in-the-perk-picker flow all want HUD-side updates; `webapp/mc/src/screens/Kit.tsx` likewise has no control yet for `overrides.easy_reload`. **→ 2026-09-18:** `bench-firmware-levers-2026-09-19.md` §21 confirms a second lever for Extended Mags, `$TMP` t9: it tops the clip up by clip x t9 / 100 raw rounds at once and raises the reload cap to clip + t9, written once per life after `$SPAWN`. Today's Extended Mags ships as a compile-time ×2 on the catalogue numbers instead; `$TMP` t9 is a cheaper wire-only alternative if the perk ever needs to apply or clear mid-match, but whether it applies per slot or across every slot at once is untested. **→ 2026-09-18 (third sitting):** `$TMP` t6 confirms a matching wire-only lever for Quick Hands (x1.55 reload time at t6 = 50, against a x1.5 prediction); today's Quick Hands ships as a compile-time x0.5 instead. `decision` + `build`.

- **S51 🟡 PERK CHARGES RUN ON THE MATCH CLOCK, NOT ONCE PER LIFE.** Tony 2026-09-17 night: "we can do perks across lives too, we could allow a grant every 5 minutes regardless of how many deaths bc we have the phone hud", then **3 minutes** as the shipped period. **Why it is the better shape:** a once-per-life charge REWARDS DYING, because dying is how it refills; a cooldown on the match clock rewards surviving and creates timing decisions, which is what arena shooters are built on. The phone holds the match clock, survives the player's death and needs nothing from MC, so this works with no coverage. **Rules:** the clock starts at MATCH START, not at a player's first spawn, so every charge lands at the same moment for everyone and a late joiner gets no free one; one charge is held at a time and an unspent charge never stacks; a second trigger during an active window is refused, not queued; the HUD must show the timer or the perk is invisible and unplannable (the HUD session owns that). **The family, each a 3 minute charge:** Overshield (a block of shield, spent not permanent), Overclock (about 15 s of faster cycle and more damage), Resupply (an instant full magazine mid-fight, no reload), Sweep (10 s of the nearby-enemy list, then dark again), Field Dressing (heal to full over about 2 s, cancelled by a hit). **The argument this creates, on purpose:** a cooldown perk is nothing for three minutes and then decisive for ten seconds, against a passive perk worth about 300 ms in every fight. Players should disagree about which is better. Every one writes the gun, so all of them queue behind recoil, spawn protection and the operator resync (the HUD session's `_holdAccuracyWrites`), and each needs a state table saying what happens if the effect expires while the player is down or the match ends. **→ 2026-09-18 bench: the write-during-reload blocker is GONE.** A mid-reload `$WEAP` plus `$AMMO` does not break the reload: the write applies AND the reload still completes afterwards, debiting the reserve (magazine 0 → 5, reserve 192 → 187, 2.9 s later, twice). So Stim Pack, Overclock and Adrenaline can all write mid-life without dodging a reload. One design rule falls out: a writer must not treat its own `$AMMO` restore as final while a reload is in flight, because the gun refills on top of it. Depends on S50's set landing first; the family is listed as the next wave in [`perk-design.md`](perk-design.md) §3, each row naming its gate. `decision` + `build`.

- **S42 🟡 BUILD STANCE, FLINCH AND RECOIL (node-driven accuracy), ON BY DEFAULT.** Tony 2026-09-17: default on, host can turn off; **and recoil is ours too** ("lets use our own recoil"): the catalogue keeps `t21` = `t22` (native walk off, F230), and the node lowers the ceiling step by step during a sustained burst and restores it after release, at rates we choose; the phone rides on the tagger's Picatinny rail. Bench 2026-09-17 cleared the mechanism: a bare mid-life `$WEAP` with new `t21`/`t22` keeps the gun firing and taking hits (71 shots through 12 writes; 13 hits taken during 20 writes), applies in **30-90 ms**, does not revive a dead gun, but **resets the magazine to `t39`, the reserve to `t40` and live accuracy to `t21`**; `$AMMO` sent straight after restores the live counts exactly. A written ceiling is honoured on a non-walking gun too (`Tactix-9498` at a fixed 50/50: 12 of 32 hits, 38%, near-miss whizz-bys heard at the target). Accuracy-model misses send **no `$HIR`** (the victim still plays its `missShotHit` near-miss sound and flashes, per the 2026-09-09 bench, so they are silent to our software only): hit rate 38/40 at live accuracy 90, 13/13 at 70-80, 7/18 at 50-60. Required guards: one writer, latest state wins; never write between a reload-lever pull and the refill (a write mid-reload was not measured); `$AMMO` restore after every write; account for the accuracy reset in the flinch design; log every write. HUD: stability bar from `$ALCD` token 2, STEADY/MOVING/RUNNING chip, flinch jolt (brx-hud owns `app/src/hud`). **→ 2026-09-18:** recoil is BUILT (commit becafa1c), and its writer was rebuilt and proven on hardware (F259, closed). Stance and flinch are not built (the seams are in `spec/node.md` §3.15). Left: stance, flinch, the HUD parts, and the write budget (F274). Run `bench-firmware-levers-2026-09-19.md` §21 before building stance or flinch: if `$TMP` t4 drives live accuracy with no magazine reset, all three move off `$WEAP` plus `$AMMO`. **→ 2026-09-18, §21 settled: CONFIRMED.** `$TMP` t4 drives live accuracy in 30-90 ms with no magazine or reserve reset, so recoil, stance and flinch can all move onto it. It is last-writer-wins against the gun's own fn 23 smoke, and the smoke's own timer resets it regardless, so all three need the single-owner design S55 proposes, with a rule against writing while a smoke is active. `build`.

- **S43 🟡 THE CHARGE RIFLE IS A PRE-CHARGE AMBUSHER: ONE CHARGE PLUS 2 TAPS KILLS.** Tony 2026-09-17: nobody lands a second charge in a 1v1. Bench 2026-09-17: a full charge takes 3-4 s by feel, can be **held indefinitely**, costs 10 rounds and +56 heat; a tap costs 1 round and +14 heat (`t24`); heat locks out at about **103** for about **4.8 s** and decays about 30 per second. **`t5` sets the charge damage and `t37` the tap damage, independently.** Rule, derived per game from the pool (Tony: we set the pools): `pool − 2×tap ≤ charge < pool − tap`; at the 115 pool, taps 20 and charge 85 (charge + 1 tap = 105, + 2 taps = 125). The combo costs 12 rounds and 84 heat (under the lockout). Depends on F226 (F225 closed 2026-09-18). **→ 2026-09-18 (perks bench):** the tap cadence is 285 ms, not the 500 ms placeholder, so charge plus two taps kills 570 ms after release (`experiment-log/2026-09.md`, the perks bench entry item 7). `decision` + `build`.

- **S13 🟡** **Per-player kit powers beyond the pool** (Tony 2026-09-07). The per-player POOL override
  (`loadout.overrides`, KIT) covers health and armour and shipped 2026-09-07. The same per-player idea could
  carry more: a damage or fire-rate modifier, a respawn-delay handicap, extra lives. Each needs a home on the
  wire before it is worth a control: pools ride `$PSET`, weapon numbers ride that player's `$WEAP`, respawn and
  lives are node-side. Decide which are worth it before building any. `decision`.

- **S47 🟡 TEAM ROLE LIMITS AS A GAME CONFIG OPTION, NO DEFAULT.** Tony 2026-09-17. A loadout-policy rule such as "at most 1 LONG per team", on the arsenal review's roles (LONG, HOLD, RUSH, FLANK); the kit screen shows teammates' picks. `decision` + `build`.

- **S28 🟡 RETUNE EVERY WEAPON WITH THE PROBABILITY MODEL.** Tony 2026-09-12 ("I like the new probability research folded in, probably needs a retune for all weapons"): the sidearm pass (S22, 2026-09-12) balanced on IDEAL ttk + expected ttk at p=0.7 + one-mag-kill probability + sustained DPS + kills per kit, with a no-strict-dominance check across all 22 weapons (`docs/reference/ttk-model.md` → *Shipped 2026-09-12*). Do the same for the 19 primaries: publish the 22-row table, decide the intended tiers (assault / burst / bolt / heavies / snipers) by EXPECTED ttk at a stated field accuracy rather than by ideal ttk alone, keep the captured `$WEAP` frames and change only `wire` tokens, and gate it on the bench (a body, not a spreadsheet — ttk-model.md's own caution). Prerequisite worth doing first: one measured field accuracy (hits / shots from a real match's `ScoreRow`, now that `shots` and `hits` are both booked). **→ 2026-09-17:** Tony approved the arsenal cuts (S44) and "AR back to 100 ms, sustained fire costs accuracy". Bench data for the retune: at 100 ms with `t22` = 50 live accuracy steps 10 per 1-2 shots and reaches the floor in 9-11 rounds; recovery after release runs at about 10 points per 0.15 s and completes within 2 s, and the walk-down varies from burst to burst (step 11 to never within 19 shots) on the gun that decays (F230: one of our two guns barely decays at all). The dominance test should drop "kills per kit" (a respawn refills ammo). Arsenal review page and `archive/bench-weapons-2026-09-17.md`.

- **F281 🟡 FAST HANDS MUST MOVE TO THE MODIFIER SYSTEM IN ONE PIECE, OR NOT AT ALL.** Filed 2026-09-18 from the
  `$TMP` traces, as Quick Hands (merged into Fast Hands on 2026-10-25, which no longer pays an ammo cost). Quick Hands was `reload_mult: 0.5` and `ammo_mult: 0.8`: halve the reload, pay a fifth of the
  magazine. Fast Hands is now `reload_mult: 0.5` and `switch_mult: 0.5` with `ammo_mult: 1.0`, so the cost half below no longer exists. The trace found **t6 is a reload-time percentage**, so the BENEFIT half can become a live modifier. The
  cost half is a frame value with no traced equivalent. If only the benefit moves, a perk applied mid-life grants
  the reload speed immediately and collects the magazine cut only at the next arming, which is a free perk for one
  life. **Either both halves move or neither does.** Also unmeasured and load-bearing: whether t6 is absolute or
  additive. The magazine token is already known to ADD raw rounds and stack every life while the ammo frame ignores
  it, and a reload perk that compounds the same way is a weapon that gets quietly faster all match, which a player
  reports as a feeling rather than a bug. Cross-ref S54, F278. `decision` + `build`.

- **F5 🟡 decision** the AR's fire rate and reserve are balance choices, not the capture: `weapons.json` ships it at the native **100 ms** with **reserve 192** against the captured 384 (the 2026-09-17 arsenal rework restored the native cycle; the reserve is still half). Keep or restore the captured numbers, and say which. **→ 2026-09-18:** the gun carries the full 192 after `$SPAWN` (**F255**, closed; perks bench §6), so the reserve is not halved in play. The only decision left is reserve 192 against the captured 384. `decision`.

- **K1 🟡** kid auto-reload: `alt_reload` ships. The other mechanism, `$WEAP` t19 = 5 (AutoReload), does not reload an
  empty magazine by itself (2026-08-27); only the fire-triggered case is untested. Pick by feel. **→ 2026-09-18:** the command sheet names t19 = 6 "no reload" and 10 "bottomless": `bench-firmware-levers-2026-09-19.md`
  §19 step 7. `trigger` (bench 1.4).

- **K2 🟡** perk on ALT-fire: the ALT button cycles slots (`$BMAP,1,100,0,1,99,99`), so it is a slot-loading question;
  `$BUT` AltFire is the host-side path for arbitrary perks. `build`.

- **K6 ⬜** per-game weapon tuning (damage / fire sound / rate inside a saved game); `SavedGame.weapon_tuning` is
  reserved in `spec/loadout.md` §8. Needs its own spec. `build`.

- **F229 🟡 THE ENERGY RIFLE'S OVERHEAT IS STILL INERT, AND THE PLANNED FIX WAS WRONG.** The arsenal plan copied the Charge Rifle's `t37`/`t38` onto the Energy Rifle to switch its overheat on. Bench 2026-09-17 proved `t37` is the charge weapon's **tap damage** (t37 20 → taps land 20, t37 30 → taps land 30; the full charge stays `t5`), not a heat token. Next rung: the Energy Rifle with `t38` = 150 alone, held full auto, `$ALCD` token 5 logged. If that stays inert, diff the Charge Rifle frame's other heat-adjacent tokens (`t35`/`t36`). **→ 2026-09-17: `t38` = 150 ALONE SWITCHES THE OVERHEAT ON.** Energy Rifle on `Tactix-E20D` (`t24` 6, `t14` 90, 300 cell): heat climbs about +3 per shot net during full auto (90, 93, 96, 99), fire stops at heat 99 (after about 30 shots, 2.9 s), and trigger presses fire nothing until the lockout ends. Not ammo: every stop came with 245-268 rounds in the cell. **The Energy Rifle does not cool down on its own once locked** (Tony: "I can only fire again after I reload"): heat sat at 100-102 for 14 s of trigger presses, and **each lever pull vented about 35 heat** (102 → 67 → 32 → 0, and 100 → 65 → 30 → 0 within one hold); at heat 0 it fired again from the same magazine, and holding the lever on recharged the cell. So a lockout ends only by working the lever, about three pulls or one held pull. The Charge Rifle, by contrast, cooled by itself in 4.8 s. **Overheat sound, ear-confirmed 2026-09-17 (Tony):** the captured Energy Rifle `t35` `D122` "sounds like it reloaded"; `C19` (the Charge Rifle's `t35`) is the early-release sound of a charge, not an overheat; **`D11` (the SMG's captured `t35`) is right**, heard on a real Energy Rifle overheat ("yeah nice"). Ship the Energy Rifle with `t38` = 150 and `t35` = `D11` as `wire` overrides. Next rung: `t38` = 75, to see whether `t38` sets the lockout length. **The Energy Rifle reload is hold-to-recharge** (Tony: "like the shotgun, took me a second to figure it out"): lever taps of 0.15-0.23 s refilled nothing; holds of 0.7-4.1 s refilled the whole cell in one step, 3.5-3.9 s after the pull started (the catalogue says 2400 ms). Unlike the Shotgun it is not per shell. The HUD must say HOLD TO RECHARGE for this weapon, and `easy_reload` needs the same check F123 did for the Shotgun. **→ 2026-09-18:** `t38` = 150 and `t35` = `D11` ship as `weapons.json` overrides. Left: the `t38` = 75 rung, a check that the HUD says HOLD TO RECHARGE on this weapon, and the `easy_reload` check. `trigger` + `build`. **→ 2026-10-17:** F128 (MVP now) needs the same HOLD state for the shotgun. **→ 2026-11-01 (bench step 102, CONFIRMED, `FE30` and `E20D`, 0.4.32):** both guns locked at heat 100 after 76 rounds from 300 (about 1.3 heat a round, one round about every 0.15 s; heat at 290/280/270/260/250/240/230 read 16/30/42-43/55/67/80/92). A held lever vented 100, 65, 30, 0 over 0.5 s and refilled 0.15 s after release, debiting exactly the 76 used. The caution now says about 75 rounds; `heat.per_shot` and the sims wait for Tony (brx3).

- **F315 🟡 SAME-MAGNITUDE WEAPONS SHARE A HIT TAG.** The Assault Rifle, USP-S, Energy Rifle and Breacher all send magnitude 9, so the S56 resolver (magnitude only) names a hit "A / B" when the shooter carries two of them; the Suppressor and Toxin Rifle share 8. Tony 2026-09-23: "1, fallback to 3": tell weapons apart by IR cell (protocol, subtype), and keep "A / B" where no distinct cell exists. brx5 first logged the collision as a Low under F313. Plan: (a) the roster and catalogue carry each weapon's cell, and the phone matches cell + magnitude, then cell, then magnitude, which fixes every visible pair except the AR and Energy Rifle (both (0,0)); (b) behind a flag, off by default, move the Energy Rifle to the one free proto-0 cell (0,2) with a fn-1 `$SIR` row, after a bench step proves a (0,2) word registers (`bench-2026-09-24.md` 4.10). `build` + `bench`. **→ 2026-09-23, built:** (a) `RosterWeapon`/`WeaponView` carry `cells` ({proto, subtype, mag}, from the compiled frame) and the phone's `_resolveHitWeapon` tries cell + magnitude, then cell, then magnitude, each on the loadout then the catalogue; AR + USP-S, AR + Breacher and Suppressor + Toxin now resolve. (b) MC `--distinct-weapon-cells` (off) moves the Energy Rifle to (0,2) with a fn-1 row when it shares a cell and magnitude with another weapon in play. Open: bench 4.10, then default the flag on.

- **S-A12 sidearms 🟡** .1 ✅ **CLOSED 2026-09-11 (evening, bench):** P09 reads as "a pronounced shot, could be the Deagle"; P16 preferred for the GLOCK ("I like the deagle sound for the glock"); Q04 confirmed silenced, for the USP-S; **Deagle = X14** ("heavy rifle shot", "that could work"); reload chain D08->D07->D06 at 400 ms confirmed working. Wired in `weapons.json`: glock t27 = P16, deagle t27 = X14; usp keeps Q04.
  .2 semi-auto cadence on hardware (t20 = 7, t14 150/200/375; USP-S t25=2/t26=50 = no flash + half loudness?) `trigger`;
  .3 real Counter-Strike audio stays out of the repo (convert with `ltp_convert.py`, copy over the data port) `build`;
  .5 a stock `pistols` template in START FROM. `build`.

- **S48 🟡 PER-VENUE / PER-GAME-TYPE IR POWER FROM THE HUD ("SUPER INDOOR").** Tony 2026-09-17, watching the t2 ladder: "my preference is we control all of this. we leave the guns native outdoor mode and then we control these values from the hud per game type. we should be able to configure a super indoor mode with this too." Mechanism exists today: `$WEAP` t2 is per-weapon, per-slot and writable mid-life (S42 proved a bare `$WEAP` is safe), so MC can compile a venue/mode power level into every head. **Shape: a master level, not a per-weapon identity** — 2026-09-17 could not find a t2 that fences one weapon to a chosen distance (F231), and above ~31 every value behaves alike at playable distances. So ship it as `GameConfig` venue power (e.g. indoor_tight / indoor / outdoor) applied to all weapons, and keep per-weapon range out of the catalogue until F231's shaded re-run says otherwise. Depends on F231 and F232. Note the `$WEAP` write resets mag/reserve/accuracy, so every power change needs the `$AMMO` restore (S42). ⚠️ **2026-09-18: re-read this row before building it.** `$WEAP` t2 is a CARRIER FREQUENCY, not a power (V4_31 disassembly, `protocol/brx-protocol.md`), so "venue power from the HUD" cannot be built on t2: a low value detunes the word out of the receiver's band-pass, it does not turn the gun down. The one real emitted-power lever the trace names is the gun's own indoor/outdoor level (PWM duty about 20% against 38%), which we do not drive over BLE. Decide what "super indoor" now means before any build: a detune that costs range at every distance, or a physical fix. The carrier reading is benched at `bench-firmware-levers-2026-09-19.md` §20. `decision` + `build`. **→ Tony 2026-09-23, what "super indoor" means:** a suburban HOUSE with light eggshell paint, which reflects IR strongly; not an indoor facility or an empty factory. Today a shot at the ceiling or a wall bounces and still hits. Goal: aimed shots hit and bounced shots do not. **Acceptance:** at least 95% of aimed shots across a room hit, and at most 5% of deliberate bounce shots (ceiling or wall, well off target) hit. **Method:** a sweep in Tony's house over `$WEAP` t2 carrier detune (a few values, 1 to 31) × `$GSET` t2 receiver sensitivity (0/1, F198), 20 aimed + 20 bounce shots per cell; ship the winning pair as a `house` venue beside indoor/outdoor. Bench sheet: the next-sitting runbook. `bench` + `build`.

- **F198 🟡 Needs Tony at the bench** the reflection theory behind `$GSET` t2 is untested and may INVERT the
  current fix. Reading: low sensitivity (t2=1) may be deliberate for INDOOR play, rejecting bounced/reflected
  shots off walls and ceilings, in which case the right end state is `indoor -> t2=1, outdoor -> t2=0` — the
  opposite of what shipped. Test: play indoors at t2=0 (today's pinned value) and look for phantom hits (no line
  of sight, or hits on players nobody aimed at). If they appear, invert the mapping; if not, leave t2 pinned at 0
  everywhere. (filed 2026-09-13 from archive/HANDOFF-gset-t2-2026-09-13.md §3) Next step (2026-09-18): the one-sided
  `$GSET` t2 test, `bench-firmware-levers-2026-09-19.md` §19 step 4. `bench`. **→ 2026-10-03, moved from FOLLOWUPS.md:** indoor only, so post-MVP: MVP is outdoors only (F410, 2026-09-26). t2 stays pinned at 0 at every venue (`GSET_T2_SAFE`). Its partner is S48's house sweep.

- **Q15 🟡 THE RANGE LEVER IS REAL, BUT IT IS `$WEAP` t2 `gunRangeOutdoor`, NOT t41 (garden, 2026-09-17).**
  ⚠️ **Corrects the first write-up of this same session**, which recorded the finding against t41: the two commits on
  2026-09-17 16:01/16:04 describe our t41 A/B setup but report the t2 result. What was actually measured, mag-counted:
  **t41 is a NULL** — two slots differing only in t41 (5 vs 75, damage 1 vs 21 so the `$HIR` magnitude names the slot)
  scored **27 of 27 for the low slot against 55 of 57 for stock, at 3 m, 10 m, 20 m, 40 m and ~200 ft**. There is no
  10 m drop-off at t41=5 and no distance at which the two slots differ. **The control is t2** (F231): t2=5 lands
  nothing at any distance including muzzle-on-dome, t2=100 (the shipped value on every gun; melee 90) reaches 200 ft,
  and between them sit a floor, a transition around **13-26**, and a flat shelf from ~31 up where every value behaves
  alike at any distance we can pace out. **Still unresolved and gating everything below: whether t2 can fence a weapon
  to a chosen distance at all** — above ~31 the cone at 30 m was barely different from the t2=100 control and
  37/41/42/45 all land at 40 m on careful aim. Two confounds make the whole ladder provisional: the receiving dome sat
  in **direct sun** for the hour with the light moving (misses came in streaks of 5-6), and **the first two trigger
  pulls of any group are weaker** (F232), which handicapped the first two shots of every group fired.
  **The design intent below stands and is unaffected by the token correction.** Range is per VENUE, not one number
  (Tony 2026-09-17: "10 m for any gun outside is really short ... when are you going to be that close in a park"), so
  it scales with the venue like play volume does, and the compiler's range hook lives there — **✅ moved from t41 to
  t2 2026-09-17** (F234 closed). Target reaches, ratios first, Tony's shotgun number set at
  15-18 m outdoors: Shotgun 8-10 m indoor / 15-18 m outdoor; SMG 12 / 25-30; AR and Burst 18-20 / 40-45; Suppressor
  and LMG 15 / 30; Marksman and Sniper full reach / 60 m or the hardware limit (the field has seen hits at ~200 ft).
  **Shipped 2026-09-17 (outdoor only, `docs/weapon-design.md` §4.2):** Sniper 100; AMR/Charge Rifle 85; AR/Burst 70;
  Suppressor/Energy Rifle 55; SMG 30; Shotgun/Rocket Launcher/Rail Gun 22 (heavies corrected to the close band, one-shot
  power is meant to be earned close, not out-ranged). Only the SMG/Shotgun/Rocket/Rail values are real guesses.
  (2026-09-18: the Shotgun went back to t2 100, because 22 made it miss about half its shots at 10 m, see F275;
  `weapons.json` ships it at 100.)
  Calibration method for the next sitting, **re-pointed at t2 and shaded**: at taped marks, binary-search the LOWEST
  t2 that still registers, **full 32-round mags with the first two shots discarded** (F232 makes 5-shot steps
  worthless), or use the ESP32 receiver on a tripod for a graded detect/decode margin instead of a hit count; one
  ladder indoors and one outdoors, dome out of direct sun. Note `$HIR` token 1 names the sensor at playing distance
  (F228 is a close-range caveat only). See S48 for the HUD-driven venue control. **→ 2026-09-18 capture (cap30), how Callsign does a short
  Shotgun:** it does not shorten the shot. Its Shotgun ships `t2` = 100 like every Callsign gun; only the t12 = 70
  headset word has its own reach, `t13` 80 outdoor / `t42` 30 indoor (35.2 / 28.2 kHz under the headset's carrier formula,
  `protocol/brx-protocol.md` §6, the `2, 41` row), so a far target takes 45 and a near one can take 115 (F71). And with the app's venue on
  OUTDOOR it still sent `$GSET` t2 = 0, so the app's venue switch is not t2. Which of t13/t42 fires is presumably
  the gun's own ALT-hold level; unmeasured. Original row: sub-indoor IR power
  (Tony: indoor bounces register hits from everywhere). Lever 1 = `$WEAP` t41
  `gunRangeIndoor` (75 on all guns, 20 on melee) — **one prior positive, `docs/archive/weapon-design-history.md` §5 U2**; lever 2 =
  `$GSET` t3 `gunLaserRegion`. `$IRTX`/`$HFIRE` emit nothing on v4.32. **Run sheet:
  [`archive/bench-super-indoor-2026-09-07.md`](archive/bench-super-indoor-2026-09-07.md)** (MacBook — the rig has never run on
  macOS; find the margin before sweeping). A null is an answer. If it works, an `indoor_tight` venue preset.
  **→ 2026-09-18:** t41 in INDOOR mode is `bench-firmware-levers-2026-09-19.md` §19 step 5 (V4_30 reads the indoor
  fields only when `$GSET` t2 is not 0). `space` (bench 2.1). **→ 2026-10-03, moved from FOLLOWUPS.md:** the outdoor ladder folds into F231 (one shaded t2 ladder). What stays here is the indoor half: t41 sub-indoor power, `$GSET` t3, and an `indoor_tight` preset, post-MVP by F410 (MVP is outdoors only), beside S48. Note: the Shotgun ships at t2 30 since `9b7efa79`, not 100.
  **→ 2026-09-23 code read:** v4.32 and v2.08b emitters use the same carrier slope and select two fixed output settings from the indoor flag. Scope carrier and duty in each physical mode, then test whether the documented `$GSET` t2 / `$IRLVL` path changes that flag without using a low `$WEAP` t2 as a power setting. See R4 plan.
  **→ Broader version read:** tagger 2.01U uses 300 Hz per range point, 2.02c uses 75, and 2.02e onward uses 125. Calibrate an older gun separately before giving it the same venue range preset.

- **F63 🟡 `$WEAP` t7-t11, the secondary-fire block — a per-shot damage type?** `secondaryFireChance`,
  `secondaryDamageType`, `secondaryPowerType`, `secondaryDamage`, `secondaryCritChance`: **empty on all 20
  captured stock frames.** If t7 is a per-shot percentage that swaps the emitted `<protocol, subtype>` to the
  secondary pair, it is the ONLY way to vary a shot's damage type per trigger pull — the host cannot, because
  the gun emits autonomously on the pull. That unlocks proc weapons (a poison round on 15% of shots) and is the
  one route to a "miss" token besides F46. Probe on the RIG, counting words by protocol (aim t8/t9 at a free
  protocol: 4, 5, 7, 12, 14), and check whether `$GSET` t6 `secondaryBluetoothWeapons` gates it. `trigger` (bench C3).

- **F66 🟡 `$SIR` fn 23: one mechanism with two symptoms, or two effects?** The 2026-08-27 row called it an audio
  suppressor on the strength of `$ALCD` token 2 dropping 100 → 0. Token 2 is now bench-proven to be **live accuracy**
  (F46), so that number never evidenced the audio claim at all. Both observations stand on their own: the gun **was heard**
  to go silent, and its accuracy **was measured** at 0 for ~6-8 s. What is gone is the belief that one reading demonstrated
  both. Re-run fn 23 and separate them: is the gun silent AND inaccurate, or did the silence have another cause? Note fn 23
  forces accuracy to literal 0, below whatever `t22` floor the weapon ships, which no normal firing walk can do -- so it is
  a genuine debuff primitive either way. **→ 2026-09-18 (perks bench):** the accuracy half is measured: one hit
  drops live accuracy 100 → 0 at once, no pool moves, the gun keeps firing and every shot misses, and it recovers in
  about 3 s. Only the audio half is left: `bench-firmware-levers-2026-09-19.md` §19 step 14. Folded in from B27: `sound.md` says fn 23
  mutes the victim's gun audio for 6 to 8 s, and this run confirms or corrects that page. `ears`.

- **F67 🟡 The three numbers F46 did not pin.** The accuracy model is proven and drivable; these calibrate it.
  **(a) The recovery rate.** A native time-based recovery races the per-shot drop: at t22=0, single shots ~2 s apart held a
  flat 80 forever while a held trigger reached 0 in eight rounds. Nobody has measured how long one step back up takes, and
  that number decides how long a burst pause has to be -- i.e. whether "fire in bursts" is real advice or theatre.
  **(b) The hit probability per accuracy value.** Misses are probabilistic, not a threshold (floor 50 gave 4 × `mag=0` to
  12 × `mag=9`; floor 0 gave 16 to 12), but those samples mix pre-floor and floored rounds. Clean probe: set **t21 = t22**
  (e.g. 50/50) so accuracy is pinned from the first shot with no drift, then count `mag=0` against total rounds over 3-4
  magazines. If accuracy is literally a percent-to-hit, the printed manual's per-weapon pairs (M-4 96/91, MG-7 66/45)
  become directly meaningful to us.
  **(c) The near-miss sound's rate gate.** Spaced misses play `missShotHit` every time; three back-to-back played it once.
  **→ 2026-09-17:** (a) and (b) are measured. Recovery runs at about one 10-point step per 0.15 s and is complete within
  2 s (`Tactix-E20D`). Hit rates: 38/40 at live accuracy 90, 13/13 at 70-80, 7/18 at 50-60, and 12/32 at a fixed 50
  (S42's bench). Only (c) is left. `trigger`.

- **F39 🟡 The real `$SIR` row ceiling.** "Max 14 distinct IR recognitions per game" is a community figure we have
  never measured; `hitaudio.MAX_SIR_ROWS` treats it as a soft budget. Push a 20-row table and check every row still
  registers. Gates `hit_audio_rekey`, which is DEFAULT OFF. Lower value now that F38 has ruled the class layer off
  by default — the rekey only matters if we ever choose per-weapon audio over per-pool.
  **→ 2026-09-18:** eleven rows are proven (the F254 archive line: the `$SIR` table takes eleven rows). Left: a 20-row
  table, `bench-firmware-levers-2026-09-19.md` §19 step 11.

- **F60 🟡 NO COMPILED GAME CAN RECEIVE A HEAL OR A SHIELD.** Checked all five modes on the gun 2026-09-09:
  `medic` reports `registers: False` in tdm, ffa, infection, lms AND extraction, i.e. no compiled `$SIR` table
  carries a proto-1 row, so a medic word is discarded by the firmware with no error (the F40 "absence reports
  as health" shape). Fired at a live gun it produced no `$HIR` and no pool change at all. `fn 10` is a KNOWN
  heal and `compile._SIR_GRANT` is fns 9-22, so the row is buildable — nothing ships one. Consequences: the
  shield pool (IR-only, P16) can never be filled in one of our games, so the TEAL shield bar and A16.5's
  shield → armour handover are unverifiable on hardware; and the `healed`/`armour_up` events (F58) can never
  fire from IR either. Decide whether a heal/grant row belongs in the compiled table at all — it may be that
  we simply do not want medic words in a hosted game, in which case say so and mark shield permanently
  node-granted — but today the gap is silent and looks like a bug from the bench. `build`.
  ✅ **Narrowed 2026-09-11 (evening, bench): this is an IR fact only.** Over BLE `$LIFE,0,0,20,*` filled the shield pool of a gun armed with the golden bundle (`$HP,45,70,20`) and `$LIFE,0,0,-20,*` emptied it again, on a table with no proto-1 row. So the shield pool CAN be filled in one of our games -- by the host, not by a word in the air. The IR side (a medic row nobody ships) stays open here; the host-side lever is **F109**.

- **F109 🟡 HOST-GRANTED SHIELDS AND HEALS: the `$LIFE` lever.** Proven 2026-09-11 (evening, bench): `$LIFE,<hp>,<armour>,<shield>,*` is additive per pool INCLUDING shields and takes negatives, with no `$SIR` row involved (F60 is IR-only). So a spawn perk (overshield), a phone/BLE station, a timed regen, a medic ROLE that grants over the LAN, or a hill-holder buff can all be node-written `$LIFE` frames -- no IR word, no new firmware state, and the shield hum (A10, F44) and the pool readout light up for free. Design: which grants, from whom, with what cap. **→ 2026-09-18:** the per-grant cap guess from F58 (d) (`$LIFE,25` did nothing where `$LIFE,20` healed) is refuted for shields: grants of 10, 20, 25 and 30 all land and the gun clamps at the maximum (S29, bench 2026-09-17 step 7). Left from F58 (closed): one HP grant of 25 from low HP, which can ride `bench-firmware-levers-2026-09-19.md` §6. The designs live in S29 (shield recharge), S50 (perks) and S51 (cooldown perks). Related: S14 syphon (the first consumer), F60. `build` + one bench rung.

- **Q12′ 🟡 decision** should `hit_taken` carry the shield delta as its own field (both sessions said yes; `dmg: 0` invites
  `if dmg:` guards to drop the event)? `decision`.

- **B20 🟢** is `$LCD` token 3 the shield? Grant a shield (fn 11, friendly), `$HP` shows it, trigger an `$LCD`, read
  token 3. Yes ⇒ re-add the read in `engine.js` with a test; no ⇒ record confirmed-not-shield. `eyes`.

- **D1 🟡** the nRF radio (`NRFhost 1` / `NRFslave 1`): a bonus long-range channel only; not needed for feedback or
  attribution. Time-box the mesh tap to 30 min. **D3 🟡** reproduce Jay's 45-gun LoRa host (`reference/jay-ecosystem.md`).
  **D4 🟡** does the native "double kill" callout fire under OUR config (3 guns + ears)? `build` / `ears`.

- **F336 🟡 ASSASSINATIONS: THE MELEE `$HIR` GIVES NO FRONT/BACK SIGNAL.** Tony believes a back melee one-shots "like Halo" in native mode. Bench 2026-09-24 (Tactix-9498, PSET 45/70/0, melee 90 damage, the shooter's headset emitter, K4's arm): a back-of-headset hit gave `$HIR,4,13,5,1,90,0,1` and `$HP,25,0,0`, not a kill; a front hit gave the identical `$HIR,4,13,5,1,90,0,1` and HP 25 (measured, n=1 each). The melee `$HIR` reports sensor 4 for front and back alike, so the wire gives no back/front signal for melee. Re-arming B with `$GSET` t7 (`criticalShotModifier`) = 50 instead of 0, nothing else changed, still gave crit 0 and HP 25 on a back hit, not a kill (measured). So there is no one-hit back kill on our compiled arm, with crit 0 or 50. Whether native mode has one is untested; it is Tony's recollection only. If Open BRX wants assassinations, the phone cannot read "from behind" off the `$HIR` sensor field for melee alone; it needs a different signal (for example the phone's own heading against the victim's, or a charged/slower swing that the victim's own orientation gates). `decision` + `bench`. **→ 2026-09-24, addendum (Tactix-9498 target, Tactix-FE30 shooting, Tony covering sensor domes by hand):** measured, melee with ONLY the back dome open gave 2 hits, both `$HIR,4,13,5,1,90,0,1`; melee with ONLY the front dome open gave 1 hit, `$HIR,4,13,…`. All 7 melee hits today reported sensor 4, the GUN BODY (`protocol/brx-protocol.md` §4.1's sensor map: 0 front dome, 1 back dome, 2/3 the other two domes, 4 gun body, isolated 2026-08-26), which lay right beside the target's headset. Reading: at melee range, point-blank IR floods every receiver and the first to decode reports (protocol.md's own warning), so the gun-body sensor wins whichever dome is actually uncovered; this is a proximity artefact, not a fixed melee value. The AR control fits this map: front dome only gave sensor 0 twice, back dome only gave sensor 0 then sensor 1 (the back, with the first shot probably leaking to the front sensor). So for gunfire the sensor field does vary (0, 1 today; 2 and 4 in earlier logs), but hand-covering still did not give a clean dome-to-sensor map; a dome map needs a proper cover or the IR rig at each dome. **Conclusion for F336, sharpened: at melee range the target's gun-body sensor wins, so the melee hit carries no front/back signal.** **→ 2026-09-24, final addendum (Tactix-9498 target, its gun moved out of line of sight, all four headset domes uncovered, Tony hand-aiming at the target's headset):** back aim, measured: an AR shot gave `$HIR,1,0,…,24` (sensor 1 = back, correct), then a melee swing gave `$HIR,0,13,…,90` (sensor 0 = front, WRONG dome). Front aim, measured: an AR shot gave `$HIR,0,0,…,24` (sensor 0 = front, correct), then a melee swing gave `$HIR,0,13,…,90` (sensor 0 = front, correct); a second swing did not register. With the gun out of the way, melee now registers on a HEADSET dome rather than the gun body, confirming the earlier reading that sensor 4 was the nearby gun body winning by proximity. The AR follows the dome correctly in both rounds (n=2); the single back-aimed melee reported the front dome instead (n=1), an unexplained miss, not yet a pattern. Back-melee repeats are running to test whether that miss is real or noise. So a front/back ("assassination") signal from `$HIR` at melee range is not yet established either way with hand-held aiming geometry. **→ 2026-09-24, back-melee repeats (target's gun still out of sight, no shooting):** measured, back melee with all domes open gave `$HIR,0,13,…,90` (sensor 0); back melee with the FRONT dome covered by hand, back and sides open, gave `$HIR,0,13,…,90` (sensor 0) again. Tally: a melee landing on the headset reported sensor 0 in 4 of 4 (back ×3, one with the front covered; front ×1). The AR in the same setup tracked the dome (back → 1, front → 0). Reading: the headset labels a melee hit as sensor 0 whichever dome receives it, and the gun body labels it 4 when the gun is near, so **a melee `$HIR` carries NO direction, and an assassination cannot come from the hit report.** Caveat: hand covering can leak (small n, hand-held). **Still open, a design question only: a backstab would need a non-IR signal**, not a fixed-geometry re-test of the `$HIR` field.

- **U11′ 🟡** which `$SIR` function, if any, is a real STUN in OUR table? fn 23 is the smoke (accuracy to 0, no pool change, 2026-09-18); the enemy-polarity
  shortlist that registers a hit and moves no pool is **8, 24, 25, 26, 27, 28, 35** (fn 3 drains shield, so damage);
  ally 31, 32, 34 are genuine status functions (re-measured from depleted pools). Only a human holding the gun can name
  them. **Narrowed 2026-09-10 (F73, closed — `archive/followups-closed.md`): enemy 8 and 24-28 are swept and written
  up** (fn 28 registers with nothing at all, fn 8 is silent but flashes and buzzes, fn 24-27 fire one long
  grenade-ish clip). **Left here: enemy 35, and ally 31 / 32 / 34** — bench-queue rung **BQ-D6**, whose three
  run-voiding traps are mandatory. Moot for the product if F15 ships. **→ 2026-09-18:** `$STUN,<ms>` is a candidate native
  stun (`bench-firmware-levers-2026-09-19.md` §4); enemy 35 and ally 34 are levers §10, and ally 31 and 32 are levers §19 step 3.
  **→ 2026-09-18, §4 confirmed: `$STUN,<ms>` IS a real, native, SILENT stun**, about 6 s at `$STUN,6000,*`
  (a control run fired 5 of 5 pulls; the stunned run blocked the next two pulls and fired again at +6.08 s). It
  needs no `$SIR` row at all. Because the gun plays no sound of its own, the node must play the cue: Tony picked
  `X17` by ear, which matches the command sheets' entry for the concussion grenade ("high pitch
  ringing and temporary disabling of tagger"). This is a workable EMP-grenade primitive, cheaper than fn 23.
  `trigger` (bench 1.5).

- **F406 🟡 AN ARMOUR PICKUP POWERUP IN A SHIELDS GAME.** Tony 2026-09-25. Today's shields-game rule
  (`health.max_armor === 0` on the GAME, `engine.js` `shieldRegenOn`) already fits: a hit drains shield, then
  armour, then health (`engine.js` ~4097), and the F341 pool-repair guard checks armour only when the game
  has armour (`engine.js` ~6148, ~6243), so granting armour on top of a zero-armour game should not fight it.
  **Open question: the gun.** A shields game arms `$PSET` with max armour 0, and the firmware may clamp a
  player's armour above that ceiling. The pickup likely needs a mid-life `$PSET` raise, the same shape as the
  Overshield grant. Bench question: does the gun hold the granted armour, and does it still drain shield, then
  armour, then health, in that order? `bench` + `design`.

## 4. Audio and voice

- **E5 🔴** phone-side audio channel: the HUD plays a bundled/hosted clip through the phone speaker on a presentation
  event (no per-gun USB load, no fixed-id limit). Today the app plays no game audio. Home of a custom announcer. `build`.

- **S30 🟡 THE TAGGER SPEAKS THROUGH SETUP.** Tony 2026-09-12: "add audio out of the guns during steps of MC — some voice that makes sense for stage preparation." Today a gun is silent from the armory scan to the T-10 klaxon. Mechanism already in place: `apply {frames, preview:true}` (A9.1) may carry `$PLAY`/`$SFLASH` in `connected`/`kitted`/`lobby`, and every player has a character voice (A15: `intro`, `boast`, `status_*` roles on the gun). Design: a `setup` event class in `presentation.events` (`source: mc`, gated by `announcer`, volume at the try-out level 69 — the gun is at arm's length) fired by MC at the phase steps it already owns — gun bound to a player (`bind`/`welcome`: "Linked" / the character's `intro`), kit opened (`assign.kit_open`: "Choose your loadout"), config acked (`ack_config`: "Loadout locked — stand by"), all ready (kit→lobby: "Waiting for the host"), START scheduled (`start`: "Get ready", then the existing countdown cues). One line per step, once per phase, never over a try-out. Ids from the on-gun catalog (`status_*`, `intro` families) and EAR-CONFIRMED before shipping (A17's rule); the `silenced` preset drops them. Contract: an `A33`-shaped row (event class + the MC-side triggers); the node writes the frames verbatim as today.

- **S31 🟡 PICK YOUR VOICE ON THE HUD, AND HEAR ITS INTRO WHEN YOU DO.** Tony 2026-09-12: "play the intro sound when you pick the voice, and let players select it on the HUD." Today the voice (`Player.voice_slots`, A15's 24 characters) is HOST-set on MC's Kit screen, and A9.1 already makes the gun speak a sample when the host changes it — make that sample the character's `intro` line (catalog role `intro`, e.g. V21), at the try-out volume 69. Phone side: a VOICE row in the kit editor beside PRIMARY/SECONDARY/PERK (padlocked when `policy.hud_select` is false or the host fixed it), a `loadout_request {slot:"voice", id}` (contracts §5, additive `slot` value; MC validates against `gameconfig.VOICE_PACKS`, applies, re-sends `assign`, answers `loadout_ack`) and the same intro sample written to THAT player's gun through the preview `apply` path so the pick is heard where it is made. Ready ENDS a voice try-out like a weapon try-out (A10.4). Ear-confirm each character's intro id first (A17); one row per character in `voices.py`. Pairs with S30 (setup voice lines) — the same `setup` class carries the intro.

- **S1 leftovers 🟡** sound catalog: Tony's by-ear audit: **249 of 2477** distinct ids in `~/.brx-mcp/sound-audit.jsonl` (101 new on 2026-09-11 evening, in two sittings) and **`fx:hit` is COMPLETE** (all 122: 105 in the audit file + the 17 judged 2026-09-07 that live in `hitaudio.py`'s comments). New armour-family takes for A17's pool if it ever wants a fourth: H35/H39/H40/H54 "hammer on metal"; H52/H53/H58 "metal bucket"; H134/H135/H136 "typical hit" (health-hit candidates, health ships silent by decision). Still to hear: every other fx category; the category-driven picker in the MC game-mode editor. **2026-09-18:** folded in **158 new community labels** from the LaserTagMods BRX Audio sheet (`mcp/tools/soundbank_community.py`), plus 224 that differ from ours and 622 that agree; **20 ids** the sheet reports broken since firmware v4.30 are flagged `community_flag_noise` and still need our own ear check. **2026-09-20:** regenerated with the full audit file and recovered repo findings (291 catalog rows now marked checked, 214 with listener notes), promoted 34 confirmed runtime/bench uses, and the public table now exposes every category, description, measurement, availability, transcript, use, note and community label. `ears` + `build`.

- **S9 🟠** event sound pass on the gun stage, mostly closed by ear 2026-09-11 (evening) — what is left is the mode-preset sweep. `extraction_closing` = V114 ("10 seconds", Halo voice; VX0R rejected, it is the numbers/menu announcer). `extraction_complete` = VS7 ("Objective complete" with a call sound, Battle Company announcer voice; VQ8 rejected, the Nexus commander is a zombie/creature voice; VR7 is the same words in an Indian-accented male, kept as a note). `unstoppable` = VX0U ("Domination", Halo voice). `killing_spree` stays VA7K (both reads are clean; VA7K keeps the sting and matches the shipped VA7H/VA7E/VA7Q family). **`extraction_tick` = JAS, in the QUEUE slot (token 4)**, replacing the U100 trial: Tony heard JAS (10.7 s) as "a cool extraction sound, intro hype music" and asked for it to loop for extraction — the tick already re-fires every ~10 s, so JAS in slot 4 queues cleanly (F42.1) and never cuts an announcer line. JAQ (11 s, "good extraction sound too, ticking in the background") is the not-yet-assigned candidate for the window-open phase. U100 and U13 are both real ticks (U13 brighter); U100 goes back to being F44's shield-loop trial. `healed`/`armour_up`/`shield_up` now have sound (see F58(a), closed tonight). Wired: `presentation.py` carries a per-event `slot` field now, `presentation.EVENTS` is pinned by `test_presentation.py`, and `extraction_tick` is `JAS` with `slot: "queue"`. Still open: the mode-preset sweep, and assigning JAQ. `ears`.

- **B11 🟢** "Open BRX connected/disconnected" voice: ids are VA99 / VA9A; back up, convert, USB-load. `build`.

- **P19 🟢 DOES THE NATIVE SHIELDS GAME'S HUM BLOCK ITS OWN VOICE LINES TOO?** Filed 2026-09-25 from the bench sitting A F347 finding: our BLE-driven `$PSET` t23 shield hum (A10) blocks the audio queue for as long as the shield is up. Tony, on whether the stock Callsign Shields mode has the same bug: "maybe its bugged in native too who knows." Untested: whether a native (phoneless, on-gun) Shields game plays the same continuous A10-family hum and whether it blocks the gun's own native voice lines the way it blocks our `$PLAY` queue. `bench`.

- **B14 🟡** voice-pack selection: every character voice uses one 22-slot layout (sound catalog), so the per-character
  map is now derivable without P3. `build`.

- **B28 🟡** do guns talk gun-to-gun in phoneless games? `sound.md` and `gameplay.md` explain phoneless multikill
  lines as the guns sorting it out "over their radio mesh"; `dev.md` says flatly "nothing propagates gun-to-gun".
  The dev sentence is scoped to what a BLE host can observe. Either the mesh claim needs evidence or the dev
  sentence needs its scope written in. **→ 2026-09-18:** `bench-firmware-levers-2026-09-19.md` §13 steps 1-2
  (listen for `$DD`, then a passive IR capture at a death) answer part of it: a one-hit kill sent NO `$DD` at
  all, and step 3's protocol-15 sweep (magnitudes 1-39) found no native audible callout on any word, though
  every magnitude registered silently. Reading stands: nothing native propagates a kill callout gun-to-gun;
  Callsign's own kill voice is an app-side `$PLAY`. A dying gun itself emits no IR on death (confirmed with a
  control: 12 s of silence on the receiver after a BLE kill), so any gun-to-gun signal at death has to be a
  host-sent `$IRTX`, not a native emission. `capture`.

- **B29 🟡** voice pack: 16 slots or 17? `sound.md` gives a 17-row slot table confirmed on hardware 2026-09-07;
  `dev.md` says sixteen ids on the wire with the slot mapping unknown, and its own sample frame carries 16.
  17 declared field names against 16 wire ids is a real gap, not a typo. **→ 2026-09-18:** V4_30 reads 17 sound
  ids in `$PSET` t7-t23; `bench-firmware-levers-2026-09-19.md` §19 step 10 checks the slot alignment. `capture`.

- **F120 🟢 THE UNSTOPPABLE MEDAL PLAYS NO AUDIO.** It fires, the bundle carries its `$PLAY` frame, and VX0U is `on_gun`. Both cheap theories refuted (both guns were in earshot; 0.1.8 postdates the medal path by 6 days). Narrowed by a success: the voice slot demonstrably works (kill lines play through the same form), so the fault is VX0U itself — the only medal sound that is `voice:game_mode` not `voice:medal`, with in-repo precedent for clips silent over BLE (`compile.py:1148`). [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) E1. `ears`.

- **F114 🟢 WRONG SOUND ON A DEAGLE KILL** — "groaning heavy breathing", identified as VA6 (5.96 s, the male `hurt_loop` slot). First ear ever on A15.3. `low_health` REFUTED (all nine kills at hp=45/armor=70) and a bad kill-line id REFUTED (the male kill pool is clean). Leading untested theory: it came from the VICTIM's gun. The store holds no sound envelopes, so this cannot be settled from the desk. [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) E2. `ears`.

- **F214 🟡 THE HEAVY BREATHING STILL FOLLOWS THE DEATH SCREAM** (Tony, 2026-09-13), after F149's fix. NEW and narrowing: the frame ring shows `$PLAYX,0,*` **is** written at death, so the stop is sent and the loop survives it. Same sound as **F114** (VA6, the male `hurt_loop` slot); sits beside **F158** (whether that `$PLAYX,0` also clips the NATIVE scream, never benched). One gun, one death, listen for the scream and then for what follows — that run answers F158 and F214 together. [`archive/game-test-2026-09-13.md`](archive/game-test-2026-09-13.md) E1. `ears`.

- **F262 🟡 THE GUN'S NATIVE SHIELD-HIT SOUND IS WRONG SOMETIMES.** (Filed as F260 and renumbered the same day: main took F260 for the accuracy over-report, and an id is never reused.) Bench 2026-09-18, Tony, stripping a 120 shield 20 at a time: "it played the wrong shield hit sound sometimes". The `$HIR` trace for that run shows the shots landed on TWO different sensors, some on the headset (token 1 = 0) and some on the gun body (token 1 = 4), so the suspicion is that the native sound tracks the SENSOR struck rather than which pool absorbed the hit. The shield hum and the shield-hit sound are native and we do not write them (S45), so if this is real the fix is either a `$SIR` row per sensor or a node-played cue over the top. Cheap to settle: fire ten shots at the headset alone, then ten at the gun body alone, with a shield up, and listen. `bench` + `ears`.

- **F59 🟠 ON-GUN AUDIO LAGS THE LED BY ABOUT A SECOND, AND IT IS NOT OUR SCHEDULING.** Tony, bench
  2026-09-09: *"the leds update on the gun and then a second later there is the hit sound ... the delay is
  weird"*. Measured on one hit, stage enqueue timestamps: `$HIR` and `$HP` at +0.000s, **`$PLAY` at +0.000s
  (FIRST)**, then the first `$GLED` also at +0.000s, the rest of the animation following. So the node sends the
  SOUND BEFORE the light; the gun renders the light immediately and starts the clip ~1 s later. **Reordering on
  our side cannot fix this** — that was the obvious first theory and the measurement kills it.
  Two candidates left, and they want different fixes: firmware audio latency after `$PLAY` (nothing we can do
  except stop pretending the two surfaces are simultaneous), or LEAD-IN SILENCE in the clips themselves (fixable
  by picking or trimming ids). A17 already knows the bank has tail problems -- `H03` passed a rapid audition and
  failed heard solo because a hit sound is mostly tail (F43) -- so a lead-in is entirely plausible and has never
  been checked. **Measure it before theorising**: play one clip with the receiver capturing, and time the gap
  between the `$PLAY` write and the first audio. If it is the clips, the fix is id selection; if it is the
  firmware, the LED language should stop assuming light and sound land together.
  Owner: the audio lane (A17). Found by the LED lane, and the LED side is not at fault. `ears`.
  ✅ **The clip side is RULED OUT, offline, 2026-09-11 (evening):** `mcp/tools/soundbank_leadin.py` (stdlib + numpy, reads the raw s16le/44.1 kHz `.LTP` bank, first crossing of -40 dBFS relative to each clip's own peak, 5 ms windows) measured the whole shipped hit path at 0.000 s lead-in — H02/H36/H37/H22/H43/H06 all start immediately. Across all 2,477 ids on the gun only three exceed 0.5 s and none exceed 1.0 s (worst: J100 0.90 s, V108 0.90 s, SW31 0.57 s — long ambient/rules tracks, not hit sounds). Every id in `presentation.EVENTS` tops out around 0.1-0.2 s. **What is left is firmware latency after `$PLAY`, and it needs one filmed rung, not more theory:** phone at 240 fps, a batched `$GLED,6,6,6,0,10,,*` + `$PLAY` frame, light-to-first-sound off the video, repeated once for a slot-4 announcer line, once for a slot-1 effect, once for a real hit off the emitter. Narrowed from "measure it" to "film these three specific numbers"; stays `ears` + a camera.

## 5. Lights

- **S2 leftovers 🟡** presentation profile: the WRITE UI (preset picker + switches; today `PUT /api/config`);
  per-event override editor with the catalog picker; objective/VIP emitters (`Session._alert("objective_scored")`,
  `survivors_win` for infection); `bomb_detonated` X12 vs X13 (Tony: X13 might be a sniper); **6b** the headset flash
  LED (`$LED,9,1,1,1,*`; native hit flash is ≥ 2× ours by wall reflection; bound the ratio with an ND filter; try `$LED`
  tokens 3/4; does `$LED` need a spawned gun; plan `archive/bench-flash-control-2026-09-05.md`); CLI `GameDriver` still paints
  the team colour in play (align with `presentation.headset_frames()`). `build` + `eyes`.
- **S2 Lows** (polish round 2026-09-04, no behaviour at stake): `merge` rejects `{"preset":"custom"}`, unhashable preset
  500s, bare `{"preset"}` KeyErrors; `_colour` admits 8 and tids 4–7 while compile's `_HLED_SEEN_COLOURS` is 0–3
  (`$HLED,8` unverified); an alive-event static `$HLED` under `in_play: dark` stays lit; medal `delay()`s and event
  GLED steps not cancelled by `_endLocal`/panic; `_reassertDeathBlink` not gated on `!resync`; `alert()` plays in
  `armed`; `syncPlayerAdvert` sets `playerAdvert` before `start()`; `utility.js stopAdvert` swallows errors;
  `mc_confidence()` treats a phoneless rostered player as missing (intended, document); iOS `CBUUID(string:)` throws on
  a malformed uuid; Android catches only `SecurityException`; `webview_eval.py` carries a personal adb path;
  `compile.py` legacy `$WEAP` `int(f.split(",")[16])` has no guard; `_turned` not persisted or reset; 3-team infection
  survivor count is wrong (restrict to two teams in `validate()`).

- **F227 🟡 THE HEADSET FLASHES YELLOW UNDER SUSTAINED FIRE, AND NOTHING SAYS SO OVER BLE.** Bench 2026-09-17 (Tony's eyes, both logs): the hit flash turns from green to yellow after about **2.5-3 s / 18-30 hits** of continuous full-auto fire (about 10 hits per second), is still yellow for a single hit 1.4 s later, and clears to green by itself within about 5 s, including while single hits keep landing about once a second. Every hit in those bursts landed full damage, and the gun sent no extra frame when the colour changed: it is a headset-local "under fire" counter. Characterise the threshold and decay (hits at 5/s vs 10/s, time to clear), then decide whether it is the native cue for flinch (arsenal review §7). **→ 2026-09-17:** the flash colour follows the team: yellow on a team-2 victim, blue on a team-1 victim (Tony). `trigger`.

- **F216 🟡 THE HEADSET PLAYED THE DEAD/AWAITING-RESPAWN FLASH WHILE ALIVE** (Tony, 2026-09-13): "started flashing like i was dead and waiting to respawn but i was alive and fine". Not isolated in the store. The two things that make it plausible rather than mysterious are both in this session: **F209**'s burst (five death/respawn pairs in a second will leave any LED state machine behind) and **F208**'s desync. Treat it as a symptom of one of those until it reproduces alone. `eyes` — after F209 and F208.

- **F68 🟡 A MISS PERMANENTLY KILLS THE HEADSET TEAM COLOUR.** Bench-observed 2026-09-09, Tony watching a gun painted
  blue: a magnitude-0 word makes the headset **flash green exactly like a hit and then go dark, and it stays dark**. Same
  mechanism as the 2026-09-03 "a registered hit WIPES the headset" finding -- but a miss emits **no `$HIR` and no `$HP`**
  (F46), and our repaint lives inside the `dmg > 0` branch of the `$HIR` handler (`engine.js`, mirrored in `stage.py`), so the node never
  learns and never repaints. **Consequence: the first miss of a life removes that player's team identity until the next
  real hit or respawn** -- and A16.4 deliberately rests the GUN body on team colour for exactly the identity reason the
  headset just lost. Invisible today only because misses cannot happen at stock 100/100, so this ships the moment S17
  does. Fix needs a trigger that does not depend on damage: the node cannot see the miss at all, so either repaint on a
  timer/heartbeat while alive, or accept a dark headset and move team identity entirely to the gun body. **Also worth
  knowing for gameplay: a miss is VISUALLY IDENTICAL to a hit** (same green flash), so no observer can tell them apart. **→ 2026-09-17: BUILT** (commit becafa1c): `tick()` repaints the team colour
  every 5 s while the player is alive (`app/test/engine.test.mjs`, the F68 test). Left: `stage.py` does not mirror it
  (`test_stage_mirror.py` pins `_teamRepaintTick` as unmirrored), and one eyes check on a gun. `build` + `eyes`.
  **→ 2026-11-02:** Tony asked whether a recoil miss (a magnitude-0 word) flashes the headset green. It was seen green on
  2026-09-09 (above), and F227 later found that the flash follows the team. `bench-plan.md` NEXT GAME PREP P10 re-checks
  it with the team stated and a magnitude-100 control, and does the eyes check of the 5 s repaint.

- **F13 🟡** a respawn within ~2 s of death wedges the headset in the green out-blink (threshold 2.0–2.5 s; use ≥ 3 s).
  (1) ✅ floored everywhere 2026-09-11 (F34 closed: PUT refuses 1–2 s, the node floors at 3 s, the CLI already did); (2) headset-side frame pacing of
  the arming burst is unverified (echo proves the gun got it, not that the headset executed it) `eyes`.

S10's post-MVP parts (the MVP half, the L10 hold, stays in [`FOLLOWUPS.md`](FOLLOWUPS.md)), moved 2026-10-03: **(a)** a metered A/B of the down re-arm loop against a native out-blink (the "might be brighter" call was one operator, one session, no meter; main now ships `$HLOOP,1,2500`, `da8cda94`); **(b)** that rate's usable range (750 and 2000 both work, the ends are unknown); **(d)** L11 purple `$TID,4` (`$TID,4,*` + `$HLED,4,0,,,10,,*` on a head, `$GLED,4,4,4,0,10,,*` on the body; pass is purple on both; tid 4 is not an MVP team); and the `beacon`/`extracted` role signals, which have the contract (A19) but no MC-side signal, and wait on S3 extraction (MVP modes are TDM, FFA and KOTH). The ladder is `archive/bench-flash-control-2026-09-05.md` §6.

## 6. Phone HUD and Mission Control

- **Q22 🟡 CACHED-CONTEXT REJOIN: HOW LONG MAY A PHONE RE-ARM FROM CACHE?** Filed 2026-10-27 from `spec/node.md` §10 Q5. How much of a prior game may a power-cycled phone re-arm from cache with no Mission Control in range before it is unsafe or stale (§3.7)? The proposal is a `CONFIG_TTL_MS` and a stale-config HUD warning. No owner. `build`.
- **Q23 🟡 KEEP-AWAKE AGAINST BATTERY.** Filed 2026-10-27 from `spec/node.md` §10 Q6. Full brightness, keep-awake, continuous BLE and beacon scanning drain the phone over a long event. Measure the drain, then consider dimming the non-STATE zones between firefights. No owner. `bench`.

- **F600 🟢 A PHONE ON THE BACKHAUL MOVES BACK TO THE WI-FI WHEN IT RETURNS (LOBBY OR RECAP ONLY).** brx4, 2026-10-24 (F595 item 2 review). Under A28.3's LAN-first rule a phone that fell back to the tunnel stays on it until that socket drops, because `dialNow` does nothing while bound, so F588's Wi-Fi-back kick does not move it. brx1: the tunnel works, and a move back gains a little latency for one more reconnect, so it stays out. If wanted: a Wi-Fi-back kick drops a pub-bound link in LOBBY or RECAP only, never inside the config-ack window or a match. `desk`.

- **F499 🟢 REDEPLOYED CARD POLISH: THREE COSMETIC TIMING EDGES.** brx4, after F498 (2026-10-05). The card already ends at or after weapons hot; these only make it less exact. (1) An in-flight write can make the forecast early by the link delay. (2) A stale cue can make the card too long. (3) A late send cannot move a card that is already drawn. Owner: unassigned.

- **F491 🟢 AFTER AN MC RESTART, A STRANGER WITH AN ABSENT PHONE'S SAVED NODE ID AND AN UNKNOWN GUN PASSES THE F468 FALLBACK.** 0.4.19 cross-lane recheck (brx3, 2026-10-05): the node-map fallback checks no identity proof. Post-MVP hardening: the MVP trust model is the local LAN plus the MC token. Owner: unassigned.

- **F316 🟢 THE PRE-APK INTEGRATION PASS'S LOWS (2026-09-23).** The pass fixed three Highs (the clamped killing blow named a random catalogue weapon; MC's feed stayed empty after a reload mid-match; the recoil chip showed over the death screen) and two Mediums (a smoke word stole a poison kill; the briefing's LOADOUT label was clipped). Left, all Low: MC's LOBBY board stays clickable outside the lobby phase (the refusal now names the phase and the next step); "VIEW LOADED GAME" next to "NO GAME LOADED" on LOBBY; the stage's Charge Rifle and kit-refused fixtures pose states a real MC would not send (the gauge divides by the old clip; the change-slot hint shows under the lock banner); the stage's result screen always reads OUT OF RANGE because the harness has no transport; "callouts" names both the death screen's stat tiles and S57's IR words; a clamped kill with an unknown-magnitude hit earlier still names the one known weapon; a small clamped value can match another loadout weapon's second word. **→ 2026-09-23, the HUD visual-QA pass (QA-01..QA-24 fixed):** decisions for Tony: (a) an IR KILL CONFIRMED still does not add to K, only MC's feedback does; (b) ~~the IR word cannot name the victim~~ DONE 2026-09-24: Tony chose a second word, so the victim's `DOWN` names the card (A55); (c) MC's `hill_captured` alert banner can show beside the new hill card; (d) an MC drop marks only MC-fed K/A/ACC STALE (HP and ammo come from the gun), so K/A read STALE whenever a player is out of MC range; (e) the utility page has no night skin because `station_config` carries no `night`; (f) a kill now buzzes at night. Lows: a dead `.pill.ok:not(.callout)` selector; READY FOR NEXT MATCH stays enabled on a refused phone; `.bf .bfart` defined twice; the card's `.co` rules also match the death screen's `.down .co`; callout fields can outlive a match in `state()`; a green team colour is drawn inline at night; the briefing ellipsis cuts mid-word; the overheat wash is busy; the first medal sits off-centre; night ARMOR/HP labels at 2.7:1; the utility SCAN QR can sit below the SE fold; the connected note and idle help line are 12 px (9.5 on the SE). `build`.

- **F313 🟡 THE DEATH SCREEN'S FIELD CHECK AND ITS LOWS.** Built 2026-09-23 (S56), then simplified with Tony the same day to the killer, the killing weapon and four callouts. Field: in one real match, read a few DOWN screens against the victims' own damage and MC's board. Lows still open: a num-0 final hit has no age check; a gun-restart death can still name a weapon; YOUR MATCH's age tag also covers the phone's own deaths; FFA ties rank by order; the `:has` offset under the level 2/3 warning needs Chrome 105 or Safari 15.4 (use a `data-warn` attribute instead); the old `down-recap` stage has no step. **Two weapons in one loadout can share an IR magnitude** (Assault Rifle, USP-S, Energy Rifle and Breacher all send 9), so the phone names both ("A / B"). The cure is a distinct magnitude per weapon within one player's loadout at compile time; it touches the balance files, so it is brx1's call. Per-life accuracy is left out on purpose: the gun counts rounds, not trigger pulls. `bench` + `build`.

- **F331 🟢 POWERUPS LOWS (polish 2026-09-24).** Fixed 2026-09-24: the restored item is re-validated, the AdvertGate floors restarts at 300 ms and backs off 1 s after a failure, a stunned player out of range drops the claim, the console strip hides with the flag off, the Python stage decodes byte 15 `taker`; the armour number at max_armor 0 was already fixed. Open: the station screen says BY PLAYER 7, because neither `station_config` nor `station_update` carries the roster (a contract change, not a Low); the overshield `$LIFE` mode 2 on a dead gun is unmeasured (bench 3.3 item 7). `build` + `bench`. **→ 2026-09-24, bench 3.3 ran item 7 on a live gun:** the overshield clamps to the `$PSET` max and needs a mid-life `$PSET` re-send to hold above it (see S58); the dead-gun mode-2 case named here is still unmeasured, and so is a hit draining the overshield first.

- **F355 🟡 MC VISUAL QA ROUND 2: THE LOWS.** Filed 2026-09-24 from the MC VQA round 2 (the Highs and Mediums are brx3's `lane-a/mc-vqa2` batch). L1 "RESPAWN 0:00" stays red (say RESPAWN DUE). L2 "BEST COVERAGE 0:00 OF 10:00" beside 42 s of hill time, and the time limit used after an early end. L3 the Internet pill is mixed case and shows with the tunnel OFF. L4 ITEMS team tags are unlabelled, and "PICK AN ITEM ABOVE" sits by RELEASE, not ASSIGN. L5 GAMES reads TDM PLAYING before anything is loaded; the first KOTH tap does not show in the rail. L6 the ARMED gun cards carry 25 text nodes at 9 px. L7 the SPECTATE link's focus ring cannot be seen. L8 the feed history is lost after an MC restart. L9 MC has no screen for A60 enrolment and trust, and nothing says when the identity is ephemeral. L10 PANIC is two taps deep during LIVE. Owner brx3. `build`

- **F359 🟡 HUD VISUAL QA ROUND 2: THE LOWS.** Filed 2026-09-24 from the phone HUD VQA round 2 (the Critical, Highs and Mediums on main are branch `hud-vqa2`; R2-01/03/10/11/22 belong to the alert redesign). R2-22: ENEMY DOWN by a teammate uses the same styling as your own KILL CONFIRMED (alert redesign). R2-23: with Location off, two filled primary buttons compete on the picker. R2-24: during the death flash the slot label reads "PICKUP ASSAULT RIFLE 02/0". R2-25: the scan rows still show raw dBm values. R2-26: the team dots stay at night. R2-27: the `live-shields` stage label says "spawn at 0", which F348 superseded. Also open from R2-07: the pre-game, loadout, result and diag labels are still 11 frame px (8.7 on the SE screen); the in-game screens are gated at 11 on screen. `build`.

- **F360 🟡 F356/F357 EDGE CASES (narrow).** Filed 2026-09-24 from the F356 final review. (a) After an MC restart from a LIVE snapshot whose post-whistle write failed, `_arrival_cap_recv` derives the cap moment by sorting stored facts on `t_recv`; a `t_recv` tie between two synced nodes breaks by the eff order, not true arrival, so it can land on the wrong side of the tie. Carry the store row id as the tiebreaker. (b) `_end_on_frag_limit` sets `cap_recv` after the whole batch: a same-node multi-kill flush whose second kill lands in the tie band still gets a kill confirm. Owner brx3. `build`

- **F362 🟢 INTEGRATION REVIEW X1-X10, THE LOW FINDINGS LEFT OPEN.** Polish loop 2026-09-24 on the X fixes. (a) X9 guards only the alert and pool cards: an MC `medal` item that went silent and is displaced by a kill fires `_eventLeds` again when it comes back. (b) A spree fold marks a folded medal-only item as said, so its IR twin stays silent and nobody voices that kill. (c) `adopt_orphan` breaks an even split of game bytes towards the higher byte, not the newest report. (d) The death scream enters the audio model before `_death` clears the fill window, so it counts as stuck for up to one tick. (e) A must-hear line in the first seconds of a Shields life flushes the spawn line and the klaxon too (normal must-hear behaviour). (f) A pool repair inside the fill window sets `_prevShield` to the maximum, so the fill's answer does not end the window (it expires after 5 s). (g) An overshield grant before the fill's answer bases its write on shield 0. (h) The stage ends the fill window outside the live phase and in the tutorial; the engine does not. **→ 2026-09-25, the MC/contract review's Lows left open:** (i) `_arm_station` sets `restarts` to 0 before the station's first status arrives; (j) the station snapshot still leaves out `assoc` (the tally is now in it); (m) Polish Lows: a suppressed kill moves `last_kill_t` but adds no chain entry; one tunnel bucket per IPv6 address (key by /64?); the refusal-log count is lost if a flood stops; the frozen-kill oracle reads MC's own `cap_recv`; a crash inside the 2 s snapshot debounce can lose the last lead change, so the first kill after the resume says it again. (n) Pre-existing, for Tony beside A63: a late death inside the tie band makes `_reconcile_end`'s `t`-order probe move a frag-cap end back to a crossing the board passed only for a moment (a team kill took it back), the kind of crossing F363 now ignores on a resume. (i) and (j) stay because each changes what the ITEMS panel flags: (i) a first heartbeat that carries only a `boot_count` is judged at its arrival time, so a reboot before the lock can count as a restart; (j) a restored `assoc` would flag every held station OFFLINE until its first heartbeat after an MC restart. (k), (l) and three (m) Lows are closed (2026-09-25). `build`.

- **F107 🟢 LOWS FROM THE 2026-09-11 (LATE, SECOND SESSION) POLISH LOOP.** Noted, not fixed: (a) `net.py _fire_node` never forwards `gun_fw` while `_on_node` copies a `fw` key that never arrives (the `app_ver` shape again); (b) `_role_due` is not cleared on end/recall/panic (the phase gate in `_push_role` covers it); session.json `v` stays 1 though the shape gained `stations`/`game_no`; (c) F57 suppresses the grunt even when the profile writes no `hurt` line (announcer off, pre-A15 bundle): one fully silent hit per life there; (d) a reload pull while stunned starts the HUD RELOADING takeover off the frozen pre-stun reserve; (e) the stage logs a `warn` on every EMP because no profile carries `stunned`/`stun_over` cues (the phone is silent) — **candidates surfaced 2026-09-11 (evening) from the S1 `fx:hit` pass: H20/H21, "hit then electrical pulse, could be EMP disable"** — not auditioned in context, just noted while auditing the wider `fx:hit` batch; (f) `utility.js` `?stage` persists `settings.mc = 'stage://mc'`; (g) `Recap.tsx STATION_TID_NAME` duplicates `Items.tsx TID_NAME`; `types.py Stun.duration_s` is `int` while the validator accepts a float; contracts §10 rows A18-A20 sit above A1; CLAUDE.md still says amendments A1-A14; (h) E1 leftovers: no Designer editor for `mode_params` (not even read-only) and no phone-side consumer; (i) A19 leftovers: `beacon` / `extracted` have no MC-side signal (see S10); (j) fixed: `rc.end()` (`app/src/reconcile.js`) now books every re-armed slot (`acctWrote` + `setPrev`), so a stun before the next `$ALCD` restores the re-armed pair; a held heavy keeps `setMag` (magazine only) on purpose (brx4, confirmed on main 2026-10-04); (k) `restore_snapshot` resets an out-of-range stored `mode_params` value to its default with no log line; (l) the `role: utility` status from a bound player logs once per heartbeat. `build`.

- **F14 🟢** HUD moment nits: a `gain` inside the 250 ms rare-moment guard is dropped (deliberate); the night hit-chip
  lost the shooter's team colour (deliberate); `engine.js` drops a `gain` when a frame damages and grants in one tick.

- **F17 🟢** lives cap: DOWN recap shows LIVES LEFT only if `config.respawn.lives` exists; no mode sets it. `build`.

- **F19 🟢** after a PANIC the HUD shows the plain kitted screen; add a "HOST STOPPED THE MATCH" pill. `build`.

- **F32 🟢** (was G7) the perks menu on the phone is too small and hard to find. `build` (check `hud-review-2026-09-03.md` first).

- **F250 🟢 THE NIGHT SKIN SHOWS NO AMMO GAUGE ON A PIP WEAPON.** `app/www/index.html` hides discrete pips at night (`[data-env="night"] .pips > i{display:none}`) and styles a thin bar in their place, but a pip weapon has no bar, so a Rail Gun or a sniper rifle shows the number alone at night. Found 2026-09-17 while fixing F248; it is older than the night skin work and it is the same on every pip weapon. Decide at the bench whether night should keep dim pips, draw the thin bar for pip weapons too, or stand on the number. `eyes` + `build`.

- **F111 🟢 TRY-OUT OVERLAP NOT REPRODUCED** — "READY UP overlaps the damage line" was reported on the iPhone, but at 891x411, 667x375 AND 812x375 with the demo payload there is 27px of clearance and no overlap. Hypothesis: the real MC-pushed `WeaponView` renders more stat rows than the demo's four. Needs a device screenshot or the real bundle in the harness. [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) C4. `eyes`.

- **S59 🟢 HALO SHIELD HUD.** Tony 2026-09-24: BUILT, variant C "Visor": a 16 px bar on the top edge, Halo blue, red when low or broken with a red frame tint, a lime overshield layer by day (no fade, only hits), red-only at night; no words, numbers or timers (DOWN means waiting for respawn); health only bottom left; no armour number or bar in a game without armour. The gun LED keeps one teal pool. Lows fixed 2026-09-24 (the stale creep after a stun, the demo.js `$145` idiom). Open for Tony: a brighter night creep rail. Today's colour measures 1.74:1 against its fill (not 1.86), so the screens gate holds it at 1.7 (was 1.5); a brighter night colour costs dark adaptation. `build`.

- **S53 🟠 SMOKE: THE HUD MUST TELL A FLASHED PLAYER WHY THEY CANNOT HIT ANYTHING.** Tony 2026-09-18, on seeing fn 23 work: "we obviously have to show in hud what is happening to the player who got flashed". Without it the player pulls the trigger, hears their own gun, watches nothing land, and concludes the gun is broken. **The node needs no new wire support**: the victim's own `$ALCD` accuracy token drops **100 → 0 in the same millisecond** as the `$HIR`, and `engine.js` already parses that token for recoil (`_recoilObserve`, the `$ALCD` case). So the tell is: a `$HIR` that moves no pool, together with live accuracy at 0. Recovery is automatic and visible on the same token (0 → 2 → 4 → 7 → 12 over about 3 s), so the HUD can show a real countdown rather than a guess. Do: a takeover on the phone that names the effect and shows it clearing, plus the gun-body LED and a cue, since a player looking down the sights is not reading text. ⚠️ **Naming (Tony, same conversation): call it SMOKE, not a flashbang.** A flashbang should sting, and fn 23 deals exactly zero damage; a weapon carries ONE `<t3,t4>` key so it lands on ONE function, and we cannot blind and damage with a single word. A real flashbang needs two words (two shots, or a station firing twice), which is a design with a cost and belongs in its own row. The HUD half is the `brx-hud` session's file. `build` + `decision`.
  **Built 2026-09-19** (the HUD tell, `engine.js` `_smokeObserve`). Open: a smoke sound, and whether accuracy recovers
  in steps (the Haze notes disagree with `SMOKE_MS`; if it steps, the tell clears after about 0.4 s).

- **S6 🟡** kill the legacy shims (Tony: "we dont need to support legacy at all"): `presentation.EVENTS` `multi`/`medal`
  and `compile.cues()` `multi`/`medal`; `cues.team_led` + the pre-A11.6 bundle fallback; engine "older MC" defaults
  (`swap_ms` 850, kit-open flag, `feedback.cue`), `restore_snapshot()` pre-A11 normalising; the scorer's "kind stays
  kill" comment. Keep the "server predates this UI" banners. One sweep, regen the golden bundle, cut an APK. `build`.

- **S27 🟡 ONE-TAP "UPDATE THE APP" SCREEN (after store builds exist).** Tony 2026-09-12: a phone behind the newest build gets a full-screen HUD prompt with one tap into the Play Store / App Store listing; the store URLs and the newest version ride MC's `welcome` (A29 carries the build report). An OS push notification is the later step (needs APNs/FCM).

- **F20 🟡 decision** kill confirm during a reload is deferred until the RELOADING takeover ends (~2 s). `decision`.

- **F24 🟡** MC-owned session totals (`session_totals` in the `score` push) so the phone's tally matches the laptop. `build`.

- **F26 🟡** (was F15) accuracy attribution unverified: `$HIR` shooter field → `player_num` as `scoring.py` assumes?
  Two guns, two phones, ten shots. `trigger`.

- **F27 🟡** (was F16) reload takeover timing: time `$BUT,2` → `$ALCD` per weapon; correct `weapons.json` **`reload_ms`** (there is no `reload_s` field; the old name here sent a bench pass looking for a key that does not exist). `trigger` + `ears`.

- **F29 🟢** (was G3) the low-health alert is now logged when it fires; verify it in a match (V2). `eyes`.

- **F130 🟡 A HOT-JOINED (NEVER-SYNCED) NODE'S LATE FLUSH CANNOT MOVE THE END.** A24's replay orders facts by `t`; a node that never completed clock sync has its facts re-based to `t_recv` (contracts §4), so a late flush from it is scored at arrival time and can never reveal an earlier cap kill. Documented in `_match_facts`. Options: refuse the frag-cap rule for unsynced nodes (their kills count, their timestamp cannot decide the winner), or force a sync before the hot-join spawn (E5). Decide with the first field case.

- **F176 🟡** a gun echoing the same wrong magazine every time has only RE-PUSH or STANDBY as an exit; decide whether a
  repeat mismatch should decay to an advisory. `decision`.

- **F177 🟡** a mode switch re-teams by INDEX and rebalances only when a side would be EMPTY, so an uneven roster can
  land 7/1. Decide whether it should balance evenly; the confirm now shows the split either way. `decision`.
  **Decision first:** the newer contract deliberately defines READY as player intent and preserves it across a
  head re-push. Excluding stale-head players from the displayed total would also make MARK ALL READY unable to
  affect its own count. Settle whether this row wants a second "current head" count or different wording before
  changing behavior. `decision`. **→ Tony 2026-09-23:** keep READY as player intent and flag the stale phones in the count, e.g. `6 ready · 1 updating`, so the host sees why START refuses. `build`.

- **F186 🟡** `recall`/`panic` are deliberately unwatched by end-delivery; decide if a recall should be confirmed. `decision`.

- **F204 🟢** nothing on the wire reports headset battery level or link quality. Checked 2026-09-13: no protocol
  field carries it, and the phone exposes no headset health of any kind. A weak or dying headset can only be
  observed by a player, never measured or surfaced by MC. (filed 2026-09-13 from archive/HANDOFF-gset-t2-2026-09-13.md §3)
  `build`.

- **F266 🟡 ON A SLOW LINK THE NODE CANNOT TELL A REAL ROUND FROM ITS OWN WRITE COMING BACK.** Recorded 2026-09-18 as a known limitation, with the machinery for it deliberately NOT shipped. A round that leaves the gun INSIDE the accuracy write's echo window is not booked, because its `$ALCD` still reads above the number we wrote and cannot be distinguished from the reset. At the measured write latency of 30 to 90 ms the window is narrower than a weapon's fire interval, so it never happens and both the shot count and the displayed ammo are exact on the bench. The lane built a carry-and-book-at-close mechanism for it, found it **unexercised at real latency and WRONG at 150 ms** (it over-counted by two, because the window closes on the first real round before the write has landed), and deleted it rather than carry unverified code that is wrong in the regime it exists for. The limitation is commented at `ammo.js` `acctAmmo`. If a field link ever gets slow enough to matter, this is the row. `build` when a real link proves it.

- **F12 🟠** (raised from 🟡 2026-09-09) ⚠️ **the STITCH is not just lossy, it INVENTS parity-valid words.** Rig
  qualification 2026-09-09, a real gun firing a known word (`proto=0 player=0 team=1 mag=9 sub=0`): every whole
  read was correct, but the ambiguous stitches each offered a second candidate that ALSO passed parity —
  `proto=4`, `proto=1`, `mag=137`, `mag=41`, `sub=1`, `sub=2`, `player=16`. Those are the exact fields F46
  (magnitude 0) and F63 (protocol) measure, so an ambiguous stitch manufactures the signal. Only **7 of 45
  bursts** were whole words, so this is the common case, not the edge. Until the firmware assembly bug below is
  fixed, any word-content experiment must count `WORD`/unambiguous-`STITCH` lines only, and prefer a count
  ("did a word arrive") over a decode where it can. Original row: the VS1838B capture firmware splits one frame into 2–4 pieces (a real gun 3/44
  whole). **Captures are no longer blocked**: `native_capture.py` stitches every split (a split loses exactly one
  duration, 2026-09-03) and the grenade session ran on it. Still open: the firmware assembly bug itself (log `micros()`
  at frame start/end, then raise `IDLE_GAP_US` past the measured hole or stitch in firmware), and the rule that
  `loopback.py` runs before any IR session. `build`.

- **F30 🟡** (was G5) a game whose rules fix the weapon/perk did not apply them; no evidence captured; repro with the config id. `capture`.

- **S7 leftovers 🟡** reconnect (S7.1/S7.2 built + hardware-validated): gap-death re-arm (a gun that died while the app
  was closed and does not re-report `$HP,0` is re-armed as alive; decide whether reconcile re-probes once); the
  dead-player rejoin path is untested on hardware; a soft reload left the native BLE link half-open (release on
  teardown). `trigger` + `build`.

- **F112 🟡 THE CAM BUTTON CRASHED THE iPHONE** — `NSCameraUsageDescription` was absent, and iOS hard-terminates on camera access without it; `android-setup.sh` had carried the permission all along, only iOS was missing. Fixed in `scripts/ios-setup.sh` 2026-09-11, **not yet verified on device**. The QR join scanner shares the permission (`app.js:429`), so it stays even though the look-through is dropped (S21). Why Android also failed was never diagnosed. [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) A6. `build`.

- **F126 🟡 THE iPHONE DEBUG PANEL FONT IS INFLATED** — `-webkit-text-size-adjust` is set nowhere in `app/www/index.html`, so WKWebView auto-inflates text in `#diag` (a scroller). One line to fix; compounds F122. [`archive/game-test-2026-09-11.md`](archive/game-test-2026-09-11.md) A4. `build`. **→ 2026-09-12:** BUILT: `-webkit-text-size-adjust:100%` on html/body; screen-truth pins the computed value. Confirm on the iPhone (WKWebView cannot be reproduced in Chromium).

- **F317 🟡 MISSION CONTROL HAS NO OUTDOOR OR HIGH-CONTRAST THEME.** MC visual QA 2026-09-23 (M25): the console has one dark theme, and a laptop in daylight at a field may be hard to read. A design question for Tony: whether MC needs an outdoor or high-contrast theme, and who switches it. `decision`. **→ Tony 2026-09-25: POST-MVP** ("would be good to get some daylight gameplay experience before I weigh in on that anyway").

## 7. Protocol, firmware and research

- **R5 🟡 OPEN v4.32 PROTOCOL QUESTIONS.** Filed 2026-10-27 for brx3 (the doc-rot pass moved them out of `protocol/brx-protocol.md`'s "Still open" list). None had an id. (1) `$BHIT`'s v4.32 shape and effect. (2) `$HFIRE`'s 11-field behaviour. (3) `$LCD` and `$VOLTS` tokens 3 to 4 (the `$VOLTS` discharge sweep is **Q20**). (4) `$SIR` p5 to p8, and the functions that register but move no pool. (5) The gun-to-headset link protocol. (6) Gen1 command differences. (7) The `$RV`/`$RP`/`$KK` family. (8) `$SP` winner and end-game semantics. No owner. `bench` + `research`.
- **Q25 🟢 BENCH: ADR-0001 CONFIRMATION 1, HOST MODE NEEDS A LIVE HOST.** Filed 2026-10-27 for brx4 (the doc-rot pass). `docs/adr/0001-companion-rider-architecture.md` (*Confirmations still owed*) records it as unconfirmed, and no bench run covers it. Arm a game from the phone, disconnect, play a couple of kills and watch the sight. The prediction is that it stays red and silent; if it self-fires, the native-mode fallback widens. No owner. `bench`.
- **Q24 🟡 A GUN STATE PROBE WITH NO SIDE EFFECTS.** Filed 2026-10-27 from `spec/node.md` §10 Q7. Does any command short of `$SPAWN` make the gun report `$LCD` (HP, armour, ammo and "configured")? S7.1 restores pools from persistence, so it is less pressing, but it is still the only way to catch a gap-death (`spec/node.md` §3.10). No owner. `bench` + `research`.

- **R4 🟡 USE THE STOCK FIRMWARE IMAGES FOR DESK RESEARCH, WITHOUT HOSTING THEM.** Filed 2026-09-19. A community member posted seven stock images (tagger v2.01U to v4.32, headset v1.27 and v1.34) and a v5-to-v6 audio pack. They are kept off the repo in `~/brx-firmware-private/`. Plan: [`firmware-image-research-plan.md`](firmware-image-research-plan.md). **→ T1 complete 2026-09-21:** `mcp/tools/fw_commands.py`, the seven-version [`reference/firmware-commands.md`](reference/firmware-commands.md) table, private-file/hash guards, and F301-F306 for the six names absent from the protocol. **→ T2 screamers complete 2026-09-21:** the v4.32 code-read pins the blocking audio wait, 1,024-slot/1,023-byte-usable UART rings, persistent split-frame parser, and `$*` cleanup; precise bench checks are A1c, A4, A7b and A7c. **→ T2 untested levers complete 2026-09-21:** eight separately provisional readings and controlled next steps are in the experiment log and levers sheet; the undefined protocol-15 “perk/proximity” meanings are explicitly blocked on source clarification. The September v4.32 read contradicts the seven-field `$BHIT` and `$SPAWN`-shield claims (both labels unproven after the 2026-10-26 re-check); hosted effect IDs 0–52 now have a recovered v4.32 switch; RAM-table loading and several native/headset paths remain open. **→ T3 complete 2026-09-22:** all 128 inventory rows carry a sampled-version vocabulary gate; `$VERSION` then `$PING` is the older-gun probe, and the existing safety tier remains authoritative. Core Open BRX vocabulary appears in every sampled tagger; `$CONNECT` joins at 2.08b; the five known-safe candidates `$AS`, `$IT`, `$KK`, `$SP` and `$UP` appear only in 4.32. No command was sent. **→ T4 complete 2026-09-22:** the audio comparison is complete. T5 read-only research is authorised; flashing needs a separate decision. T2's hosted function switch is mapped, but the RAM-table loading path remains unresolved. **Human path:** ask Battle Company in the open outreach thread whether stock images may be hosted; until written permission, hosting remains no. Publishing derived facts is decided: behaviour level only (F324, closed 2026-10-27). `research` + `decision`.
  **→ T4 complete 2026-09-22:** the verified ZIP has 213 entries but only 211 audio payloads; 193 match the
  off-gun bank, 18 differ and none add an id. The streaming comparator extracts/copies no audio, and hashes alone
  do not justify catalog descriptor changes. R4/T5 read-only research is authorised; any flash remains decision
  first. The hosted function switch is now traced for IDs 0–52. RAM-table loading and headset routing remain open.
  **→ 2026-09-23 code read:** the ranked S48/F293/protocol-15/F308 findings and bench discriminators are in the plan.
  The "five-field formatter" is the headset `$BLINK` builder (2026-10-26 re-check). The victim gun's `$IRTX` frame to its
  own headset is the candidate source for native protocol-15 magnitude 2; the headset's own fatal-hit path runs only in zombie mode.
  These are code readings, not bench proof. No command was sent and no image or decompile entered the repo.
  **→ 2026-09-23 broader pass:** Code read, not bench-proven: private function indexes cover all seven images. The gun carrier slope changes
  from 300 Hz/point (2.01U) to 75 (2.02c) to 125 (2.02e onward), despite the same `$WEAP` name. Native v4.32
  protocol-15 magnitude 2 has state, team, player-ID and repeat gates; hosted reception takes another path.
  Headset mode 5, protocol-9/10 output and many dispatch branches still need interpretation. See the R4 plan.
  **→ Native-mode follow-up 2026-09-23:** Code read, not bench-proven: `$AS` stores base mode and rules separately. Modes 0–2 and 5–6
  take different recovery setup paths; the latter clears armour and health recovery values and uses a shorter
  post-timestamp delay (6 s versus 15 s, code-inferred). Native hits use compiled handlers instead of
  a nine-field `$SIR` table. A mode-5/6 death branch writes team 3 and rebuilds the loadout; the kill path
  queues a serial request with protocol 15, magnitude 2, and the killer's ID and team. Complete effect mapping and
  the headset's serial-versus-autonomous source remain open. [Block 2b of the runbook](bench-2026-09-24.md#block-2b-the-native-kill-word-and-the-firmware-readings-r4-70-min-plus-20-optional)
  tests the fatal-hit source and receiver after the screamer transport controls; it does not resolve FFA,
  Survival or score rules. The native
  protocols 0–14 now have a bounded effect map in the experiment log. `$AS` action 1 sets the FFA
  same-team flag; TDM/Survival clear it, while their team choice can use prior scratch state. The
  headset serial parser can load those eleven numeric fields, but the gun's command prefix remains unknown.
  No command was sent.

- **F300 🟠 DECODE THE REST OF `$QUERY` BEFORE EXTENDING ARMING READ-BACK.** Split from F271 on 2026-09-21. F271 now proves the confirmed first five fields (player id, team and pool maxima). The remaining reply carries a `$PSET` sound id, gyro flag and an undecoded per-weapon-slot loop. Decode those fields from the stock images/captures, determine whether a single reply is stable or needs polling, then extend the comparison to voice, per-slot damage and fire sound. `$SIR` and `$BMAP` remain unreadable. `research` + `bench` + `build`. **→ 2026-10-26 (code read, brx-rea firmware pass 2, not bench-proven):** the `$QUERY` reply carries 12 slot pairs (damage byte, fire sound), and its gyro field is a live sensor read. One reply is a snapshot, so a read-back needs no polling.

- **F301 🟡 DOCUMENT `$CLEARDEVICE` WITHOUT SENDING IT.** T1 finds the exact name in tagger 2.02c through 4.32; the safety rail already denies it as a paired-headset-record clear, but `brx-protocol.md` has no row. Confirm the handler in T2/T5 and add the denied shape/effect to the protocol. Never bench-send it. `research` + `build`.
  **→ 2026-09-23 code read:** a branch adjacent to the spelling appears to call a persistent-state reset routine. Literal references make the command mapping provisional. Keep the deny rule; do not bench-send it.
  **→ 2026-10-26 re-check (code read, not bench-proven):** the 2026-09-23 mapping was off by a fixed shift. `$FACTORY` reaches the gun's settings reset, not `$CLEARDEVICE`. `$CLEARDEVICE` takes no arguments and tells the radio module to clear its pair list, format its storage and reset, so the phone and headset must pair again. Keep it denied.

- **F302 🟡 DECODE `$FREE` BEFORE IT CAN ENTER THE PROTOCOL.** T1 finds it in every tagger image and nowhere in the protocol or safety rail. Locate its dispatcher/handler, record tokens and side effects, then decide denied vs confirm-required before any bench send. `research`.
  **→ 2026-09-23 code read:** no direct handler reference is confirmed. The nearby v4.32 branch controls `$SFLASH`, so it does not establish `$FREE` behaviour. Keep `$FREE` unsent.
  **→ 2026-10-26 re-check (code read, not bench-proven):** `$FREE` has a handler. It is a read-only query: the gun answers `$CHAN` with the busy flag of each of its four audio channels and writes nothing. Confirm-required, not denied.

- **F303 🟡 DECODE LEGACY `$IRH` WITHOUT SENDING IT.** Present only in tagger 2.01U and absent from the protocol/safety rail. A future legacy-handler trace must identify whether it is inbound, its tokens, persistence and version role before any bench work. `research`.
  **→ 2026-10-26 code read, not bench-proven:** inbound and RAM-only. It ignores a repeat within about 130 ms, and each non-empty token writes one global hit or health parameter. By v4.32 that role belongs to `$GSET`/`$PSET` (matched by shape, medium confidence). Do not send it to any gun.

- **F304 🟡 DECODE LEGACY `$IRL` WITHOUT SENDING IT.** Present only in tagger 2.01U and absent from the protocol/safety rail. A future legacy-handler trace must identify whether it is inbound, its tokens, persistence and version role before any bench work. `research`.
  **→ 2026-10-26 code read, not bench-proven:** inbound and RAM-only. Token 1 picks a table row; the next tokens fill numeric fields and a sound id. By v4.32 that role belongs to the `$SIR` row (matched by shape, medium confidence). Do not send it to any gun.

- **F305 🟡 DECODE LEGACY `$IRS` WITHOUT SENDING IT.** Present only in tagger 2.01U and absent from the protocol/safety rail. A future legacy-handler trace must identify whether it is inbound, its tokens, persistence and version role before any bench work. `research`.
  **→ 2026-10-26 code read, not bench-proven:** inbound and RAM-only. It sets up a shot: a value, a minimum interval (floored at 65, probably ms) and three sound ids. By v4.32 that role belongs to `$WEAP` (matched by shape, medium confidence). Do not send it to any gun.

- **F306 🟡 DECODE HEADSET `$SER` WITHOUT SENDING IT.** Present in headset 1.27 and 1.34 and absent from the protocol/safety rail. Read the headset handler and determine whether it exposes a serial/PIN or mutates persistent state; keep any real identifier out of logs. `research`.

- **F307 🟡 DECIDE HOW TO REPRESENT THE 18 V5-TO-V6 AUDIO REPLACEMENTS BEFORE ANALYSING THEM.** R4/T4 proves only that `VA8F VA8J VA8O VA8P VA8T VA8V VA93 VA97 VA99 VA9A VA9C VA9E VA9K VA9M VA9Q VA9R VA9S VA9U` differ byte-for-byte from the v4.32 off-gun bank. The current catalog intentionally describes the physical v4.32 bank, so do not overwrite its measurements or transcripts with update-pack facts. Decide whether to keep that fixed baseline or add explicit pack-version provenance; only then run a private decode/listen pass, publishing descriptors only and never audio. `decision` + `research` + `ears`.

- **F320 🟡 DO HEADSETS SEND THE NATIVE PROTOCOL-15 KILL WORD IN A HOSTED GAME?** Code read, not bench-proven (7b7d7b08; `firmware-image-research-plan.md`, the 2026-09-23 log): the v4.32 gun and the v1.27/v1.34 headsets treat protocol-15 magnitudes 0-3 specially, and magnitude 2 is the native kill word, which the headset appears to send on a fatal hit (one native capture, 2026-09-04, source unknown). S57 is NOT at risk: its callouts use magnitudes 21-28 and the phone treats only 21-39 as the bus (brx4, `engine.js`), so a stray (15,2) takes the beacon path and can at most overwrite `state().beacon`. Bench: a hosted kill with the ESP32 receiver beside the victim's headset, logging every protocol-15 word (`bench-2026-09-24.md` Block 2b). Cross-ref R4. `bench`.

- **F321 🟡 FIRMWARE HIT AND TRANSMIT GATES.** Code read, not bench-proven: hit handling gates at about 55/125/160/250 ms, and the headset holds a 51-tick transmit gate. Fast weapons, S57's de-duplication window and F315's cell matching all assume every word lands. Bench: rapid repeated words from the ESP32 rig at falling spacings, counting what registers (Block 2b). `bench`.

- **F323 🟢 A `$HIT` SOURCE VALUE AS A HOST LEVER.** Code read, not bench-proven: the `$HIT` parser passes through a source (sensor) value it parses, which could let the host mark a hit as headset or body. A possible lever only; nothing is built on it. `bench` + `decision`.


- **R3 🟡 IS JAY (EXTREME LASER TAG) THE SAME PROJECT AS LASERTAGMODS?** `reference/jay-ecosystem.md` presented JBOX/JCUBE/JBOX Mini/JTOWER/JHALO/JEDGE as his devices; `reference/lasertagmods.md` and CLAUDE.md credit JEDGE and JBOX to LaserTagMods. Two sources disagree, so the ownership claim was withdrawn 2026-09-12. Settle it (channel about page vs GitHub org commit authorship); it decides the public credit line. **→ 2026-09-18:** the drive Jay shared holds the JEDGE, JBOX and JHALO sources, and `reference/lasertagmods.md` already cites "Jay's JEDGE 6.0 source". **Decision for Tony:** ask Jay for the credit line he wants, then fix the warning in `reference/jay-ecosystem.md`. `research` + `decision`.

- **F162 🟠 Needs Tony at the bench** characterise the remaining venue controls after the 2026-09-13
  receiver finding. `$GSET` t2=1 crippled reception; player and utility heads must keep t2=0 at both venues
  (F197/F198). The native ALT toggle changed aim tolerance, with hits at ~200 ft in both states; it is not
  the remedy for the outdoor reception failure. `$WEAP` t41 matches the stock catalogue at both venues.
  **→ 2026-09-17: t41's effect is MEASURED and it is nil in outdoor mode (F231/Q15); t2 `gunRangeOutdoor` is the live control.** **→ 2026-09-18: t2 is a CARRIER FREQUENCY, not a power** (V4_31 disassembly, `protocol/brx-protocol.md`): a low value detunes the word out of the receiver's ~38 kHz band-pass, and t41 is read only indoors and only when it is itself non-zero, which is why the garden measured it inert. `$GSET` t3's effect remains unmeasured: `RANGE_ENV_OVERRIDE` stays a no-op
  and `DRIVE_IO_MODE` stays `off`. Do not enable either from the old range theory. Any future sweep needs
  fixed shooter/receiver controls and a closing control; keep t2=0 throughout. ALT notification/read-back
  is F169; indoor reflections are F198. See `archive/HANDOFF-gset-t2-2026-09-13.md` for the field evidence. **→ 2026-09-18 (V4_31 trace, LaserTagMods' drive):** the mechanism is the IR **carrier frequency**, not power (formulas: `protocol/brx-protocol.md` §6, the `2, 41` row), and the receiver's 38 kHz band-pass is the curve; t41 replaces t2 only indoors AND when non-zero, which is why it was inert outdoors; `$GSET` t3 is stored and never read. Calibrate in kHz (S48/S49). `bench`.

- **F171 🟠 Needs Tony at the bench** quantify the indoor/outdoor AIM TOLERANCE in a real angle. Measured 2026-09-13 at
  ~200 ft on a red dot: indoor tolerates ~1.5 dot-widths off centre, outdoor ~3. Roughly DOUBLE, on three guns. The
  toggle reads as a BEAM-WIDTH control at the muzzle, not as a `$WEAP` range control. **2026-09-18 gives it a
  mechanism**: the V4_31 trace shows the indoor/outdoor level alone sets the emitter's PWM duty, about 20% indoors and
  38% outdoors, so the toggle DOES move emitted power even though `$WEAP` t2 does not. Needs F195 to convert
  dot-widths to degrees. `manual/fix.md` step 4 ("Wrong indoor/outdoor mode?") states only the field result, no
  emitted-range change; add the power reading there only once a bench confirms it. `bench`.

- **F195 🟡 Needs Tony at the bench** record the stock BRX Pro sight's dot angular size (MOA). Nothing in `docs/manual/`
  or `hardware/` has it. Needs the sight and a tape measure at a known distance, NOT a range session. `hardware`.

- **F167 🟡 Needs Tony at the bench** does the gun clamp an fn 9-22 `$SIR` armour grant at the `$PSET` ceiling? Decides
  whether armour above the compiled ceiling is provable again (red) instead of an amber advisory. `trigger`.

- **F168 🟡 Needs Tony at the bench** measure the pool settle window. 2 s is reasoned; the real store shows a
  body-armour pool landing at exactly +2.0 s, i.e. on the boundary. `trigger`.

- **F169 🟡 Needs Tony at the bench** Run D: does a gun emit anything when ALT is pressed during the native
  configuration step at power-on? If yes the venue reminder becomes a real per-gun readiness check instead of a
  prompt. Demoted 2026-09-13: the toggle is no longer a range suspect. `capture`.

- **F28 🟡** (was field G1) headset sensor 1 (back dome) took zero hits in the 2026-09-01 match and 69 in the nozzle
  test; `outdoorMode`, daylight and uptime are refuted. `archive/field-issues.md` F2-1 and V1. `eyes` + `space`.

- **P3 🟡** `$PSET` voice-pack token → line map. **2026-09-11:** the field is `SquadLeaderVoices` in the
  lobby `RoomIsOpenMessage`, but it was **empty** in the capture (no squad-leader voice set). To capture: set
  a squad voice in Callsign and re-host, then decode. `ears` / `capture`.

- **P4 🟢** `$AS` / `$UP` are silent on v4.32 (seven shapes); their *effect* was never probed. `trigger`.

- **P8 🟠** Callsign API capture. **2026-09-11: largely resolved** — API is **plain HTTP** (OAuth2, hardcoded
  client_secret), and the game config **did not ride REST in this capture**; it came through the SNS/SQS lobby as .NET blobs.
  Whole lobby + match message catalog and game-data model are now in `protocol/callsign-extract/protocol-classes.md`.
  **Still open:** numeric **weapon stat values** were not in the payload (names/enum only). Method that works:
  WireGuard mode, not the HTTP proxy (`capture-runbook.md`). **Decision (2026-09-18): does Tony still want the Callsign
  API view?** Every weapon's numbers now come from its own captured `$WEAP` frame (`weapons.json` `capture`), so the
  missing stat values may be moot. `capture` (Mac) + `decision`.

- **P12 🟢** `$PB*` playbook enums: silent on v4.32; a BLE probe, not in the HTTP capture (P8 did not yield them). `capture`.

- **P14 🟢** is the audio SD card removable? Needs a teardown; not worth it on a 4-gun fleet until there is a spare. `decision`.

- **Q16 🟠** beam divergence: on-axis then 10–50° off-axis at 3 m, 10 shots each, closing control. Sharp fall-off ⇒ skip
  the snoot, cut power (t41, then an aperture attenuator). Black plastic is IR-transparent at 980 nm; test any snoot. `space` (bench 2.4).

- **F285 🟡 ONE TABLE FOR HOW EACH `$TMP` TOKEN TAKES A WRITE.** Filed 2026-09-18 night. **→ 2026-09-22: DESK HALF SHIPPED.** `protocol/brx-protocol.md` now has one guarded row per token and separates a confirmed effect from confirmed repeated-write behaviour. Only t4/t8 are ABSOLUTE and t9 is ADDITIVE, ONE-SHOT; every other token stays UNMEASURED. The old unsupported t1/t2 absolute claim is gone. This row remains open for research sitting 2 steps 1 and 3-5 (§9), which now cover every unmeasured cell; the load-bearing t6 repeat (send t6 = 50 twice and time one reload) gates F281. `bench`.

- **F286 🟡 A BLE PROTOCOL PERFORMANCE AND EFFICIENCY PASS.** Filed 2026-09-18 night. Tony: a future exploration, planned for the week of 2026-09-21. Measure and cut the BLE cost of a whole match: bytes, packets and writes per life, per minute and per event, for every node and MC writer. Inputs: the write budget (F274), the screamer transport rules (`bench-screamers-2026-09-19.md`), the 20-byte packet size, and tonight's `$TMP` results (one short frame can replace `$WEAP` + `$AMMO`, and `$SPAWN` + `$TMP` t8 replaces the 28-frame twin table). Do: a per-writer inventory from the code, a measured baseline with the soak tool, then a ranked list of cuts. `explore`.

- **U2** = Q15 (t41), above.

- **U4 🟢 DOES THE 3-PART RELOAD CHAIN FIT `reload_ms`?** Six stock frames overrun a sequential model (for example the Shotgun's 0.82 s chain inside a 400 ms Shells reload), so the sequential model is wrong. Nothing in the MVP depends on it; it matters for future reload-sound work. Fire one weapon with one long chain and time it with a stopwatch. Also answers whether `t19` changes the chain. `ears`.

- **U5 🟢 DOES A HELD TRIGGER RETRIGGER THE FIRE SAMPLE FROM ZERO, OR RING UNDER THE NEXT SHOT?** It decides whether sample duration constrains anything at all, so it matters for custom weapon sound design only. Fire the Assault Rifle (1.76 s sample, 100 ms cycle) and listen. `ears`.

- **U8 🟢 `t17` VERSUS `t40`.** Every captured frame obeys `t17 == 2 x t40` and `resolve()` preserves it, but nobody knows why. Is `t40` a per-magazine count and `t17` a total? Nothing needs it today; it would matter for a resupply powerup. Set the two independently and watch `$ALCD`. `bench`.

- **Explained 2026-09-11 (F23):** the 2026-08-27 24-cell ×1.0 matrix was the GUN BODY (always ×1); the ×1.25/×2
  runs measured the HEADSET. Different sensors, both correct. Kept: one 16/16 vs 4/10 registration run under
  identical geometry (2026-09-02).

## 8. Hardware, tooling, the site and the docs

- **F732 🟡 BUILD THE IPHONE APP WITH XCODE 27 BEFORE APRIL 2027.** Apple told Tony that from then each App Store Connect upload needs the
  iOS 27 SDK. It does not block 1.0. A trial on 2026-12-28 built the app with Xcode 27.1: no errors, and only plugin warnings (filesystem,
  bluetooth-le, app). The app drew its start screen on the iOS 27.2 simulator, from the Xcode 26.6 build and from the Xcode 27.1 build. On
  GitHub's slow machine the screen stayed white for 15 to 105 s first. iOS 27.0 has no result: its simulator hung. The scene set-up that the
  new SDK needs is already in `ios-setup.sh`. **To do:** Xcode 27 on the MacBook (Tony's yes first), move `ios-build.yml` to the `xcode-27`
  image, then one real iPhone on iOS 27 with a tagger. `build`.

- **F726 🟡 THE LANDING VIDEO: THE PAUSED PLAYER CONTROLS COVER THE CAPTION ON A PHONE.** brx-site-video
  2026-12-21 ([log](experiment-log/2026-12.md#2026-12-21-desk--brx-site-video--a-highlight-video-on-the-landing-page)).
  On a 390 px phone the native controls of the paused video cover the burned-in caption; they hide during play.
  A UI change, so it needs a storyboard. The other gaps of the review (caption list check, every file bound to the
  render, part publish) were fixed in the wrap-up the same day.

- **F414 🟠 A CODEX DELEGATION THAT REPORTS BACK.** Tony 2026-09-26: "We need a followup for working with codex". What happened on 2026-09-26: (1) Codex returned 401 until Tony ran `codex login`, and nothing warned before a lane was routed to it; (2) a `codex:codex-rescue` agent (worktree isolation, `--model gpt-6-luna`) answered only "Codex task started in the background as `task-mui78jbw-tv2ia2`" and finished; the orchestrator got no completion event, `codex-companion.mjs status` later said "No jobs recorded yet", no commit reached main, and the auto-cleaned worktree left no trace. The B21 iOS toggle lane was lost and re-run on a Sonnet subagent. Build: one documented path for a Claude session to hand a lane to Codex and get a completion signal and a result (for example a foreground `codex exec -p luna` inside a Bash-capable subagent, or the rescue agent in `--wait` mode, never a detached background job); a preflight that fails fast on a logged-out Codex; where the result and the diff land. Then record it in `~/.codex/AGENTS.md` (the routing rules) and a project skill. `build`.

- **H1 🟡** reload-handle → push-button STL (version-tag it; older/newer handles differ). **H2 🟡** D-pad buttons STL.
  **H3 ⬜** Companion mount + ported audio box (with B1). **H4 ⬜** station enclosure (with B4). **H5 ⬜** skins.
  **H6 🟡** curated MIT sound pack + load guide (data-port swap, `community-notes.md`). All blocked on Tony's caliper
  measurements (reload socket, D-pad, rail). `hardware/print-files.md`.

- **B1 🟡** BRX Companion (ESP32-S3 rider): spec'd (`hardware/brx-companion-spec.md`), not built; per ADR-0001 an
  optimisation, not required. Hardware gotchas: 5 ms/char serial, 3.0–3.4 V logic, diode on RX, <300 mA, screamers
  (`reference/community-notes.md`). `build`.

- **R2 🟢** software `DUTY <0-255>` (and `PULSES`) command on the IR emitter, echoing its own duty; re-run the fn 1
  control at every duty before trusting a result. A nicety again since the emitter was fixed (2026-09-03). `build`.

- **S33 🟠 WIRE THE `ir.*` DIAGNOSTIC CASES TO `IRBridge`.** `diag/cases.py` `ir.capture`/`ir.emit`/`ir.sir_sweep` carry no send/verify and skip; their docstring said the bridge did not exist. It does (`brx_mcp/irbridge.py`, `hardware/esp32-ir-bridge/README.md` ~line 137). `build` · `bench`.

- **S19 🟢 Lighthouse pass on `/` and `/manual/`** once the photos are in: LCP with a real hero JPEG (consider
  `fetchpriority="high"` on the hero image and an eager load for the first shot), CLS (every image already
  carries width/height), a11y score, and an OG-image check with a real unfurler. The gate covers landmarks,
  contrast, targets and fonts; it does not measure load. `build`.

- **⬜ Device identifiers in text history.** Sticker ids and BLE MACs remain in ~88 old commits (the tree is
  clean; `mcp/tests/test_docs_hygiene.py` keeps it that way). Deliberately not purged: they label Tony's own
  four headsets and grant nothing remotely. Revisit only if that judgement changes; it needs `--replace-text`
  plus a `--blob-callback` for binaries (`docs/gotchas.md` has the traps).

- **F42 🟡** **the DRY-review backlog** (2026-09-07 Python review, agent team). Six bugs from that pass are FIXED
  and pushed; what is left is real but none of it is blocking. Evidence: every item below was measured, not read.
  **F42.1 ✅ ANSWERED 2026-09-11 (evening, bench):** the token slots are not equivalent — token 1 INTERRUPTS, token 4 QUEUES, and that is a property of the slot, not of the id (six trials, see `experiment-log/2026-09.md` → *the sound pass*). `presentation.cue_frames`'s token-4 `game_over` (VA33) is the one to keep: it queues behind an in-flight effect rather than cutting it, which is the right behaviour for an announcer line. `Compiler.cues()`'s `game_over`/`medal`/`multi` keys are dead — `cue_frames` overwrites them for the same resolved profile and nothing reads the stale copies — delete them on the next pass through `compile.py`. VA81 in slot 1 for the countdown stays confirmed and correct, unaffected by this. **F42.2 ✅ CLOSED 2026-09-12 (doc-rot pass):** `SENSOR`/`witnessed`/`word` moved into `bench_common.py`, the four surviving hand-rolled teardowns use `bench_common.connected()`, and `f11_ab.py` plus 39 other closed-experiment scripts were deleted (git keeps them). **F42.3 ✅ CLOSED 2026-09-12:** `led_ingame_usable.py` and `led_effects.py` went with the closed experiments. **F42.4** still zero-coverage:
  `ble.ConnectionManager` (monkeypatched everywhere, asserted nowhere), `protocol.py`'s pure helpers,
  `storage.py`, `btsnoop.py` (no malformed-capture case), `usbconsole.py`, `irbridge.py`, `mock_node`'s
  reconnect/persisted-fact ring, and ~85% of `__main__.py`. **F42.5** god modules unsplit: `state.py` 1665,
  `stage.py` 1319, `compile.py` 1163, `__main__.py` 1452 — seams and line ranges are in the review reports.
  **F42.6** smaller repeats: the mute rule 4x in `presentation.py`, the (primary, secondary, perk) unpack 5x in
  `policy.py`, `views.weapon_view` re-implementing `WeaponCatalog.hits_to_kill`, `net._send`/`_send_raw`,
  `_lan_ip` twice; in tests, the Session-builder `mk()` 5x and the API TestClient bootstrap 3x. **F42.7**
  `mc/armory.py`'s `gen` check is case-sensitive, so `"Gen1"` silently becomes `gen2_3` (pinned as current
  behaviour, not fixed); `mc/interfaces.py` documents `resolve_gun`/`evict` as "optional on fakes" but not
  `on_batch`, which `state.py` guards identically. **F42.8 DO NOT MERGE, for whoever runs the next pass:**
  `hitaudio.MATERIAL_POOLS["hit_hp"]` is `("",)` -- a deliberate empty id meaning SILENCE, not a missing
  value (health ships silent by bench decision 2026-09-07). `roll_material` tests `role in fixed` rather than
  truthiness, and `pset_foot` tests `v is not None`, precisely so a pinned `""` is not rolled over. Both read
  as defensive noise and are load-bearing: a truthiness "simplification" puts a sound back into a slot
  measured as better empty, and no test could catch it by inspecting output because the frame stays valid
  (pinned by `test_an_explicit_empty_pick_is_not_rolled_over`). Likewise `sir_table(..., class_sounds=False)`
  is a real behavioural default, not a flag awaiting cleanup: F38 proved `$SIR` REPLACES the `$PSET` pool
  sound rather than layering, so enabling it silences the material layer. The stock `$SIR` rows' empty sound
  tokens are what make the pool sounds audible, not a gap to fill. `build`.
  **Contract-DRY execution record (complete 2026-09-16): [`archive/HANDOFF-dry-2026-09-13.md`](archive/HANDOFF-dry-2026-09-13.md).**
  The remaining F42 work is the separate cleanup backlog below: coverage (F42.4), module seams (F42.5), repeated
  logic (F42.6), and the small interface/input items (F42.7).
  Contract-DRY phase 1 (`types.py`/`envelope.py` → generated `contract.gen.ts`/`contract.gen.js`) is DONE, see contracts.md
  A33. **F42.10 ✅ CLOSED 2026-09-12:** pyright gates `mcp/` in CI (`standard` mode, `mcp/pyproject.toml`). None of the
  rows below blocks a match.
  **F42.9 ✅ CLOSED 2026-09-16:** all five batches are done: generated leaf,
  arsenal, saved-game, live-row, node, station, tunnel, presentation, mode, recap and history shapes replace
  their console copies, and their producers are checked. `State.snapshot()` now composes named checked views
  into the generated top-level contract. **F42.12 ✅ CLOSED 2026-09-16:** `app/src/transport` is checked with
  strict `allowJs`/`checkJs`; the Python contract generator emits its sibling declaration, wire bodies remain
  unknown until narrowed, and the app CI job runs the checker before tests.
  **F42.14 ✅ CLOSED 2026-09-16:** `brx_mcp/stage/` is in the pyright gate. Its page and MC JSON boundaries,
  internal profile, advert, hill, stun and walkthrough state, and shared config/player/bundle shapes are checked;
  the stage/phone mirror suite remains the behavioral guard.

- **F16 🟡** `bench_common` half fixed: `BMAP` + `spawn_tail()` exist and the surviving tools use them (`stun_hunt.py` was deleted 2026-09-12); the other
  operator-fires tools (`hittest`/`damage_bench` style) and a test pinning `BMAP` to MC's `_bmap()` remain. Re-read any
  past "trigger did nothing" negative from such a tool with this in mind. `build`.

- **F131 🟡 TWO `spec/modes.md` §8 QUESTIONS WITHOUT IDS** (surfaced 2026-09-12): (a) the mid-match revive drops `$HLOOP,0,0` and the headset returns via the A11.6 respawn sequence; confirm on hardware nothing else needed it; (b) `Compiler.cues()` ships runway_30/20 and the klaxon silent while start-sequence §2 names the lines; pin by ear. `bench` · `ears`.

- **F132 🟡 HANDOFF BYTE RATCHET.** `test_docs_hygiene._HANDOFF_MAX_BYTES` is 13,400 against a one-screen intent of ~9,000; the line rule passes because the bullets are paragraph-length. Trim on each close and lower the cap. `hygiene`.

## 9. Old bench rungs

The bench-sheet aliases that used to sit in FOLLOWUPS §9, for post-MVP rows. The running order is
[`bench-plan.md`](bench-plan.md); these lines keep the method.

**Trigger in hand** (one gun, our compiled game, Tony firing):
- 1.4 **K1** `$WEAP` t19 = 5, pull the trigger on an empty chamber, watch `$ALCD`.
- 1.5 **U11′** fire enemy **35** and ally **31, 32, 34** at a held gun; report what you hear, see, or cannot do.
  (Enemy 8 and 24-28 are done — F73, closed 2026-09-11.)
  1.5a first (keyboard): `mcp/tools/ally_remeasure.py <victim>` with fn 10/11 as positive controls.
- 1.6 KotH rate-of-fire buff: while ally 31/32/34 land, hold the trigger and listen for cadence.
- 1.7 t37/t38 overheat: answered 2026-09-17 (F229: t37 is the tap damage, t38 = 150 alone switches the overheat on). Left: F229's `t38` = 75 rung.
- 1.8 **U4/U5** one long reload with a stopwatch; hold the AR trigger and listen.
- **F26** two guns, two phones, ten shots: does `$HIR` shooter id map to `player_num`?
- **F27** per weapon, `$BUT,2` → `$ALCD` up, versus `reload_ms`.
- **P4** `$AS,1,0,0,0,0,0,0,99,*` and `$UP,1,*` on a live gun: any behaviour change?
- **A10a** kit an EMPTY secondary (no perk), press ALT: expect nothing, then fire still works; **A10d** Easy Reload: ALT on
  an empty mag reloads; **A10 Quick Hands** (now Fast Hands) vs the D-family reload chain: listen for clipping (floor t18 at the chain length if ugly).
- **S7** dead-player rejoin (force-close while DOWN → come back DOWN at the real `deadAt`); gap-death re-arm.
- **S-A12.2** pistol semi-auto cadence.

**Eyes** (dim room, lit gun):
- 4.4 try-out LED strobe (unspawned pattern during tutorials): quieting token, or a mode fix.
- 4.5 `$PSET` t2 and t6: invisible to the damage instrument; push mid-game, watch LEDs, listen. Nothing ⇒ record inert.
- **A10c** Extended Mags HUD max matches the `$AMMO,0` we write (64/768).
- **B20**, **S4** (b)/(e)/muzzle LED, **S8** two-Pixel confirm, **F13** (2) headset state across the arming burst,
  **F21** on both Pixels, **F28/F29** in a match, **S2 6b** flash-LED ladder with an ND filter.
- Night mode: confirm a blanked gun stays dark once spawned (the S4 blank holds; only `$SPAWN` re-breathes).

**Ears:** **P3** voice-pack token; **W4a** Energy Launcher fire
sound (O01 ships; alternates O05 O02 O04 O06 O03; its zero damage is fixed, F165); **S9**; **S1** audit;
**S-A12.1**; **D4** does "double kill" fire under our config (3 guns); **P15** alarm id.

**Space / tape measure** (receiver on a taped mark, no victim gun):
- 2.1 **Q15** t41 ladder, `ir-range` detect%/decode%: the t41 indoor rung is levers §19 step 5
  ([`bench-firmware-levers-2026-09-19.md`](bench-firmware-levers-2026-09-19.md)) (margin first, closing control mandatory: a missing one spoiled U2). 2.4 **Q16** divergence at 3 m, 0/10/20/30/40/50°, taken in the same sitting.
- 2.2 the "halo assassinate": a back-dome melee is a different word, or the same word on tok1 = 1? (melee is magnitude 90).
- 2.3 sensor map (tok1 0/1/2/3/4) at ~5 m. **F28** back dome at field distance.
- IR range of real guns vs our emitter, outdoor mode / weapon / angle (`docs/archive/hardware/range-experiment.md`); the grenade beacon's ~18–20 ft.
- **P15** BLE link count on the target phone. **Q18** gun absent at start joining a running match.

**Grenade:** 3.2 the Hill BUFF word (a gun in the hill, receiver on its headset); 3.5 **G9**; 3.6 **G10**; the grenade captures in §2.

**Capture (Mac + iPhone, batch for a Mac day):** **P8** leftovers (the numeric weapon stat values), **P3** (set a squad
voice in Callsign, re-host; WireGuard mode, not the HTTP proxy), **G3**; re-scrape the FB group with comments expanded
(the 2026-08-24 crawl missed threads). P12 is not a capture item: v4.32 ignores `$PB*` and the cloud capture did not carry the enums.

**Decisions (Tony's call):** **Q12′**; **F5** reserve 192 or the captured 384; **F20**; **F60** a heal/grant
row in the compiled table, or shields stay node-granted; **K1** which kid mode; **P14**.

**Tool traps, kept from the old bench queue (`archive/bench-queue-2026-09-09.md`), still true for
`firemode_probe.py` and `native_capture.py`:** its RAW token index is `doc token + 1`; its shipped
`tutorial_frames()` carries one `$SIR` row and one `$BMAP,0,0` row, so a weapon or button outside those
needs `bench_common`'s own frames instead; the known-safe command list is enforced only in the MCP
`send` tool, so a hand-run script (`sendframes.py`) sends anything with no refusal; and a stitched IR
word can pass parity while naming the wrong protocol or magnitude: count only whole `WORD` lines or an
unambiguous `STITCH`, never an `AMBIGUOUS` one.

### Research sittings: done, do not re-run

Levers session 1 ran in three sittings on 2026-09-18 (the log's three "firmware levers session 1" entries):
§1 runs a-e, §4 step 1, §5 (all, including the shield flag and the sound token), §6 step 4 and §10 fn 34 (both
answered by §16), §12 steps 1 and 3 (answered by §23), §13 step 1 and step 3 (magnitudes 1-39), §16 steps 1-3 and
6.1-6.2, §18, §19 step 15 (answered by F71 and F263: one Shotgun pull sends two words), §21 steps 1-10 and 15-18 (t4,
t5, t6, t7, t8, t9), §22 steps 1-6, and §23 (all five steps). Screamers A1 and A2. F276 (the Shotgun words). The whole perks sheet
(the archived bench-perks-2026-09-18, §1-§8). F230 closed, so levers §19 step 18 is dropped.

**Pre-game check, 2026-09-19.** Levers §1 run f passed (F206's last gate). The write-up is the log's 2026-09-19
pre-game entry.

**The 2026-09-24 runbook, [`bench-2026-09-24.md`](bench-2026-09-24.md).** Blocks 0, 1, 1.4, 3.1-3.3, 4.3 and 7 step 11
ran. The results are in the log's 2026-09-24 entries.

**The archived bench-2026-09-25, sittings A and B.** The results are in the log's 2026-09-25 entries.

### Research sittings (moved from `bench-plan.md`, 2026-10-27)

The levers and screamers sittings in their old priority order. Where a sitting holds an MVP row, the
[`bench-plan.md`](bench-plan.md) NEXT list runs that row first, and its step wins.

#### Sitting 1: screamers Phase A, transport half (about 55 min; 1 gun, a laptop)

Screamers are P0. Screamers A1c (the nonblocking loop control, **F272**), A3, A5, A6, A11, A12; A4, A7, A7b, A7c and A8 run in the runbook's Block 2. A7 and A8 give the block-pacing
numbers (**F269**, **F270**); a lock-up feeds **F272**. Keep the block pause off until A7 and A8 give a number.
A3 repeats A1 on other channels and can lock the gun: power-cycle and re-arm before the next step.

#### Sitting 2: the rest of levers session 1 (about 100 min; 2 guns, ears, the rig for steps 8 and 9)

1. Levers §21 step 19, `$TMP` t10 crit chance, including the same-value re-send control (10 min). **S50**, **F285**.
2. Levers §21 step 11, and one run that asks whether t9 applies per slot or once for every slot (10 min). Extended
   Mags on `$TMP` waits on this. **S50**.
3. Levers §21 steps 12-14, t1-t3 pool maxima, repeating each same non-zero write before the second read (15 min). **S50**, **F285**.
4. `$TMP` t6 re-send: send t6 = 50 twice, then time one reload (5 min; method in the row). **F285**, **F281**.
5. Complete the F285 table: repeat same non-zero t5 and t7 writes and compare fire timing/damage; for t11 first
   prove the missing-row default sound, then write two distinct ids and identify which one plays (15 min). **F285**.
6. Levers §12 step 2 (does `$STOP` gate the trigger?), then §4 step 2 (a `$SIR` p5 stun on hit) (10 min). **U11′**.
7. **F262**: the shield-hit sound by sensor, ten shots at the headset and ten at the gun body (10 min, ears).
8. ~~Levers §2, melee.~~ **K4** closed 2026-09-24: melee works in our compiled game (bench 2026-09-24 entry, `archive/followups-closed.md`). Steps 5 and 7 (the `$BHIT`/`$FIREX` controls) stay optional, not blocking.
9. Levers §16 step 6.3: does `$CLEAR` stop a headset `$IRTX` loop? (5 min, the rig). **S57**.
10. **F282**: the compiled Suppressor against the compiled AR in a dark room: does either flash, and which is quieter?
   Then `$WEAP` t25/t26 at 0 and at a large value on one weapon (10 min; eyes, ears; method in the row).

#### Sitting 3: the recoil numbers, groups A and B (about 30 min; 2 guns on a fixed mount)

Levers §26 groups A and B, pinned with `$TMP` t4 (§21 answered how; see "If §21 moves the mechanism"): the
measured recoil numbers behind the shipped rungs. Groups C, D, E and F go into sitting 8.

#### Sitting 4: screamers Phase A, IR half (about 50 min; 1 gun, the rig)

Screamers A8b, A9, A10, A13. A13 gives the per-gun traffic budget (**F274**). A13 replays the shipped recoil writer,
which writes `$TMP` t4 only (S55, shipped).

#### Runbook Block 2b: the native kill word and the R4 readings (70 min, plus 20 optional)

The old sittings 4a and 4b. Kit: 2 guns and their headsets, the rig, a laptop and a camera, plus Phones + MC for
the hosted trials. The procedure is [Block 2b of `bench-2026-09-24.md`](bench-2026-09-24.md): native
Death Match kills N1-N3, and the short R4 checks (**F320**, **F321**, **F322**, fn 36/37 on domes 1-3, fn 18/22 on
an enemy, the stored-ID compare, native Survival and FFA). The hosted trials H1-H3 ride on Block 4.2's kills, so
they need both Pixels and Mission Control. Do not send `$AS,1`.

#### Sitting 5: match verification (about 60 min; 2 guns, Phones + MC, film)

Levers §1 run f (F206's proof) **already ran and passed**, 2026-09-19; do not re-run it here.
1. **F264** in a live match. If a gun stalls, send `$LIFE,<hp>,0,0,1,*` then `$HLED,,6,*` BEFORE any force respawn,
   and watch for a trigger answer. The row holds the gate. If the gun revives, prove its next death still shows the
   native flash (A16).
2. Levers §22 step 7: reproduce the timed-out partial reload on the Energy Rifle. **F277**.
3. ~~F237~~ closed 2026-10-16 (C.28 re-picked 5 times, quick links).
4. The stun cue: hit a player with the EMP and listen for `X17` on the victim's gun (commit `1af20536`; the row is **U11′** in [`post-mvp.md`](post-mvp.md)).
5. ~~The shield recharge cues~~ (F349) closed 2026-10-16 (A.15, Tony approved).

#### Sitting 6: levers session 2 (two sittings; 2 guns, the rig for §9 step 5)

- 6a (about 50 min): §3 `$BHIT`, §6 steps 1-3 (the shield levers), §7 (**S50**), §8 the fuse; use the levers sheet as the procedure source.
- 6b (about 40 min): §9 the crit bonus (**S50**), §10 fn 35, 38, 30, 33, 50-52 (**U11′**), §15 a headless gun (**B26**).

#### Sitting 7: levers session 4, the IR rig (two sittings; 2 guns, the rig)

- 7a (about 50 min): §11 splash, §16 step 4 (field 4 = 1), §17 station words (research: the MVP respawn station runs over Bluetooth).
- 7b (about 45 min): §20 indoor half (**S48**, **Q15**), §24 the proc block (**F63**). §13 steps 2 and 3
  (magnitudes 40-63) are optional now (**S57**).

#### Sitting 8: the recoil numbers, groups C to F (about 35 min; 2 guns, Phones + MC)

Levers §26 groups C, D, E and F, on the phone's node. The rung basis is settled (S54, `f19bd345`); the rungs to
expect are the recoil table in `spec/node.md` §3.15.

#### Sitting 9: levers gap sweep (two sittings; 2 guns, the rig for two steps)

- 9a (about 45 min): §19 steps 1-9.
- 9b (about 40 min): §19 steps 10, 11, 14, 16 and 17. Step 17 (`$AS,4`) runs only after sittings 1 and 4. Steps 12
  and 13 moved to §21 and §22; step 15 is answered (F71, F263; the emitter and its reach are F275, sitting 10); step
  18 is dropped.

#### Sitting 10: outdoor (about 60 min; 2 guns, outdoor, the rig or the S49 receiver)

**F275** (the `t13` ladder: where the headset word stops arriving). Then the outdoor half of levers §20. Then **F171**
and **F195** (aim tolerance in degrees) if time allows. ⚠ F254 is CLOSED (the eleven-row `$SIR` table). The outdoor
headset-word row was F254 before its renumber and is F275 now.

#### Unattended and long runs (no sitting)

- **Screamers Phase C** runs 1-4, 2 h each, one gun and a laptop (now unblocked with `soak --phone-pacing` built). Run 3 soaks the `$TMP` t4 recoil writer (S55, shipped).
- **Screamers Phase D** (3 h, all guns, Phones + MC, the rig), after the Phase B rules are built.
- **Screamers Phase E** (20 min), after the lock-up detector (**F272**) passes its bench validation.

#### Backlog (no fixed order; pick by setup)

- [`bench-sticks3-2026-09-23.md`](bench-sticks3-2026-09-23.md): the M5StickS3 gates. Gate 2 (IR receive, **F314**) is
  post-MVP (**F338**, Tony 2026-09-24); the Stick MVP runs over Bluetooth, Block 9 of the runbook.
  Kit: a Stick, the rig, a laptop, one gun for gates 4 and 5.
- [`bench-grenade.md`](bench-grenade.md) "Still to run": B0 first, then X, Z1-Z3, D, B, E, F (C is answered).
- The unrun rungs of the archived bench-queue-2026-09-09, except the moved ones: BQ-C2 answered (perks §1); BQ-C3 is
  levers §24; BQ-D2 is levers §2; BQ-D6 is levers §10; BQ-C8 is levers §19 step 11. Do not run BQ-A2 (`$AS,1`): it
  starts a native game, a screamer path.
- The archived 2026-09-05 flash-control, 2026-09-07 super-indoor and 2026-09-11 critical sheets are grep only.
  Critical: BC-A2 is levers §21 step 16 (done) plus grenade Z1; BC-B3 is grenade X; BC-C1 is levers §6; BC-C2 is
  answered (perks §2). Super-indoor: Q15; Tony defined S48 on 2026-09-23, and its sweep is Block 6 of the runbook.
  Flash-control: L1-L9 answered; BQ-D8 cites its rungs 9-10.
- Rows whose method is in the row itself: **F232** and the other "Later" rows of the FOLLOWUPS MVP BENCH group
  that no sheet names yet, and the post-MVP **F167**, **F168** and **F169**.

## 10. System proofs (need players, space, time)

From the 2026-09-06 verification checklist (in git history only); what was ⬜ there and is still true:
- **Hold-across-disperse 5 min**: config head written, gun left unspawned 5+ min, then `$SPAWN` + `$AMMO` goes live with
  config intact (2 min passed; the 5 min run was cut). Else the T-10 s head re-write becomes default.
  The `rewriteHeadAtT10` flag was removed on 2026-10-10 because nothing set it; rebuild it if this run
  says the re-write must become default.
- **20-minute two-node soak** (Pixel + iPhone): screen-lock one at T+5, background the other at T+10, walk out of Wi-Fi;
  BLE held, engine reconciled on unlock, outbox flushed on return, timed end fired locally on both. **F272** (which
  absorbed F163) wants the same run watched for a SILENT (not disconnected) link and the lock-up detector's recovery.
- **Phone auto-rejoin** to the no-internet SSID after 3 min out of range, mobile data on vs off, per OS.
- **Q21 🟡 iOS LOCKED-PHONE BLE.** From `spec/node.md` §10 Q10: lock mid-match, take 3 hits, unlock; did the queued `$HIR`/`$HP` reach the engine?
- **Q20 🟡 THE `$VOLTS` % TOKEN.** From `spec/node.md` §10 Q4: controlled discharge sweep of tokens 3 and 4 (HUD reads tok3 today).
- **FFA on real guns** (`play ffa A B C`, one `$TID`, FF on, distinct ids) + the **attribution fuse** (an old non-fatal hit
  does not steal a later kill) + **time-limit end / respawn ramp** (only frag-limit ends have run); infection / lms live.
- **Syphon / regen live** (`syphon=1`, `regen=1`: refill after `regen_delay_s`, re-arm on damage, no heal on respawn).
- **Config knobs on-gun**: native ALT venue setting (beam width; `$GSET` t2 stays 0, F198), kid_mode FF-off,
  volume 80 = comfortable L3, `hp=`/`armor=` echo,
  provisional weapons (`charge`, `ar`) fire.
- **Session F, objectives**: the grenade beacon relay made repeatable for the state display; Domination/KotH CAPTURE
  events score point-time; CTF GRAB/CAP/DROP with per-team `held` (needs G9); CS plant/defuse from a station;
  **extraction live** (`play extraction A B C`, station feeds ZONE/LEAVE/LOOT/PICKUP); a button-armed native gun stays
  station-respawn all match (the plain beacon alone does NOT arm, 2026-09-04).
- **Armory / muster end-to-end**: enroll every tagger (USB PIN read, rename to the sticker, power-cycle, `armory` →
  `MAP=ok`), then muster with the config-all-then-spawn barrier and Station Arming for an objective mode.
- **Node keep-alive** across shade / short lock (foreground service); **reconnect backoff** ≥ 5 s after a gun-initiated
  `$DISCONNECT` (a fresh link comes up dead); **detect a power-cycled gun** (a `$SPAWN` echoing `$LCD,0,0,0,0,0,0`
  means the config was wiped: re-write the head).
- **Three field checks from the old field-issue register** (its "Check next match" list, archived 2026-09-24; V1 is
  F28, V2 is F29, V8 is F3). Note gun uptime and any re-seated headset first.
  - **Headset team colour for the whole life** (V3): in a TDM game, look at both headsets after KIT, right after the
    whistle, and again after hits. Dark after the first hit means the phone repaint is not landing; dark after the
    whistle means the tail frame is dropped behind `$SPAWN`. F68 is the miss case.
  - **Personas sound different in a match** (V4): one player on HEAVY (the control), the other on MEDIC or RAIDER; get
    each killed. Silence on the non-Heavy persona means that pack's ids are wrong. A wrong but real sound is fine.
  - **A gun powered on mid-setup relinks by itself** (V5): with a phone kitted, switch its gun off for a full minute,
    then on, and do not touch the phone. It should relink in about 10 s and clear the MC row. If it does not, tap the
    GUN LINK LOST pill; if that works, the retry loop is dying.

## 11. Low ledgers (deferred, not blocking)

- **Code nits 2026-08-24:** `gsetdiff.py` rstrip strips all trailing commas; `btsnoop.py` assumes non-fragmented ACL;
  `command_name` strips a run of `$`; `send` vs `send_batch` reply-seq filters differ; `_fieldstart` prints
  "HOST DISCONNECTED" before the `finally`. Doc nits: standardise on 0-indexed tokens; Companion BOM total and pilot
  BLE cap wander within a doc.
- **MC build Lows 2026-08-25:** `store.py` commits per status envelope (consider `synchronous=NORMAL`); `recap` keys
  `post_end`/`parked` vs API.md `post_end_facts`; FFA winner with 0 kills / team-tie `tie` key in UI copy; `net.py` a
  never-applied seq >256 behind a newer live seq is dropped as replay; `time_req.t_node` oversize raises inside `_send`;
  UI allows `max_hp` 999, server caps 255; phone `pull_log`/`log_offer` unimplemented; `statusBody` omits `dropped`;
  `hit_taken` 1000 ms latch hardcoded; a stale-latch death reports the stale team; feed backlog not seeded from the
  snapshot; `lobby.all_acked` unused; `T.micro` contrast; PANIC copy is protocol jargon; spec §3 prose says
  `damage`/`rof` are substituted into `$WEAP` (they are not).
- **HUD 2026-08-25:** top-right cluster cramped on device; a distinct no-cam layout (design pass, Tony owns visuals);
  a browsable per-match history view.
- **Design ideas parked:** directional hit mechanics on tok1 (backstab bonus, flank callout) after field-distance
  validation; a rocket description that couples to the default health block.
