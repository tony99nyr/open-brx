# M-NODE — the phone node: per-gun engine + video-game HUD

- **Status:** built (`app/src/engine.js`, `app/src/brxlink.js`, `app/src/transport/`, `app/src/hud/`), bench-validated
  through 2026-09-04. Binds to `README.md` §2/§3, `contracts.md` §3 (`FrameBundle`), §4 (events), §5 (protocol),
  §6 (lifecycle), §7 (clock). The screens are `design/phone-hud.md`; the review log is `docs/hud-review-2026-09-03.md`.
  Pruned 2026-09-06: the original portrait layout sketch, the task list and the closed open-questions moved to git
  history (`git log -- docs/spec/node.md`).
- **Owner interface:** *the node app; consumes `Transport` (M-NET) + the per-player `FrameBundle` (compiled by
  M-MODES inside MC, delivered over the wire).* The node **never calls a frame compiler** — it writes bundle
  frames verbatim (contracts A4.2).
- **Later target:** the same engine runs on the ESP32 Companion (ADR-0001). Keep the engine a pure
  state machine over BRX frames + Transport messages + a `FrameBundle`, so it ports without the DOM
  and without a compiler — a Companion is the same verbatim frame writer in C++.

> **Invariants this module must never break (README §2, ADR-0001):** a node owns **exactly one gun** and
> its own-gun loop (arm → damage → death → respawn → local feedback → timed end) **runs with the LAN dead.**
> The gun is **host-blind about its own kills** — the node never tries to detect its own kills. But every hit
> it *takes* names the shooter: `$HIR` token 3 = shooter `player_num`, token 4 = shooter team (protocol §7q).
> The node latches **both** and reports them; MC does the crediting.

---

## 1. Scope & non-scope

**In scope:** the per-gun game engine (§3), the HUD requirements + state mapping (§4), field diagnostics +
preflight (§5), on-device log capture + export (§6), the BLE plumbing (§7), cross-platform notes (§8), open
questions (§10).

**Explicitly NOT this module:** cross-player scoring (kills/assists/accuracy — MC derives them,
contracts §4), the LAN transport itself (contracts §5/§5a, `app/src/transport/`), frame compilation (M-MODES,
in MC), the dispersed-start scheduler (M-START owns the schedule semantics; the node executes them). This
module *consumes* all four.

---

## 2. Shape of the thing

Two layers, one process:

```
   ┌─────────────────────────── M-NODE (one phone, one gun) ────────────────────────────┐
   │  HUD (§4)  ◄── state ──  Engine (§3)  ── frames ──►  BLE plumbing (§7)  ──► the gun  │
   │   glare/blackout          pure state machine          init-once, retry,             │
   │   diagnostics (§5)        writes FrameBundle verbatim  reassembler, 20B chunk        │
   │        ▲                  emits Event (§4 contracts)                                 │
   │        │                       │  ▲                                                  │
   │        │                       ▼  │  consumes assign/config(bundle)/tutorial/start/feedback/alert/score/apply/control │
   │   log capture (§6) ◄──────  Transport (M-NET client) ◄──── field LAN ──── MC         │
   └────────────────────────────────────────────────────────────────────────────────────┘
```

- **Engine** (`engine.js`) is a state machine over contracts §6. It knows nothing about the DOM or the socket
  directly — it **emits Events**, **accepts commands**, and **writes the frames it was given**. This is what
  ports to the Companion. Three rule sets live in their own modules, each driven through a host object the engine
  builds (the module header lists the host's members). `app/src/reconcile.js` owns the relink window (§3.10).
  `app/src/powerup-player.js` owns the player's side of the powerups (`powerups.md`). `app/src/ammo.js` owns the
  gun's ammunition (host `ammoHost`): the F259 shot account and its echo windows, the counts per slot and the
  HUD's ammo block, heat, the reload takeover and the RELOAD nag, and the ALT swap (§3.2a). The engine holds one
  instance of each, `engine.rc`, `engine.pu` and `engine.am`, and nothing else reads their `_` fields.
  The golden traces in `app/test/fixtures/traces/` pin the engine's gun writes and state, so a refactor that must
  change nothing keeps every trace green (`docs/gun-stage.md`).
- **HUD** (`hud/`) is a pure function of engine state (§4.4). It never writes frames.
- **The MC link** (`app/src/transport/mclink.js`, `McLink`) is the phone's one controller for reaching MC: dial,
  remember, mDNS (`MC_MDNS_SERVICE`, `_openbrx._tcp.`), the sweep and the auto-join lock (§3.19).
- **Transport** is injected. With no Transport, the node still runs from its persisted bundle — it just can't
  report or receive MC feedback.

---

## 3. The per-gun engine

### 3.1 Arming from a pushed config + FrameBundle

Kit-out (`assign{player, team, roster, catalog, policy, game}`, contracts §5) sets player + team → KITTED. The
**lobby `config{config, frames, roster}` push** → LOBBY carries the arming material. On `config` the node:

1. stores `player`, `team`, `roster`, `config`, `frames` (the `FrameBundle`, contracts §3) — persisted (§3.7)
   — and takes `config.health.max_hp`/`max_armor` as the HUD bar caps;
2. writes **`frames.head` verbatim** over BLE (§7) — the config head, **no `$SPAWN`**, no countdown sound; the
   gun sits configured-but-unspawned until M-START's T-0. The head write is silent on the gun (bench
   2026-08-25, protocol §7r);
3. **captures the gun's echo**: a configured gun answers the head with `$LCD,…`/`$ALCD,…` lines (protocol §7e).
   The node waits ~1.5 s for them. **What the echo proves:** the gun *answered*. It does **not** report state:
   `$START` answers `$LCD,0,0,0,0,0,0` (no config loaded yet), then the slot-0 `$WEAP` load answers its `$ALCD`.
   Only that slot-0 `$ALCD` proves the config loaded (F549, field 2026-10-17: a broken slot-0 frame answered only
   the zeroed `$LCD`), and only when it arrives after `$START`'s zeroed `$LCD` or after the whole head is written:
   an earlier one is the old weapon's late report (F549 r2). **Silence = the gun did not answer**: with the headset OFF the
   head write echoes nothing and the gun drops the link (`$DISCONNECT`; bench 2026-08-25 §7r), so an empty echo
   is **red after the push** (contracts §4 Readiness). Before the push, headset is amber, never red (A5.4);
4. after a successful echo window, sends `$QUERY,*` and waits up to 2.6 s after that write settles for its status
   body. A well-formed reply contributes tokens 1–5 as `gun_config{player_id, team, hp, armor, shield}`; a missing,
   late or malformed body simply omits this optional proof;
5. replies `ack_config{config_id, ok, err?, gun_echo, gun_config?}` — `gun_echo` is the most informative echo in
   the window (a slot-0 `$ALCD` when present, otherwise the first `$LCD`/`$ALCD`) verbatim; no head echo →
   `ok:false, err:"no_echo"`; an echo with no well-formed slot-0 `$ALCD` → `ok:false, err:"no_config"` (F549, field
   2026-10-17). An `$LCD` is never the proof: the head's only `$LCD` is `$START`'s zeroed one, and a late reply to a
   `$QUERY` sent before the head carries the old config (F549 r2). A BLE write failure → `ok:false` + the error.

**Pre-config probe set (contracts §3, A5.4).** Before any bundle exists — in **CONNECTED/KITTED only,
never after a head is written** — the node sends `$PHONE,*` once (starts the ~30 s `$VOLTS` telemetry so
battery exists at muster) and runs the `$STOP,*` → `$PHONE,*` → `$VERSION,*` ritual once (firmware →
`hello.gun.fw` / `status.fw`). `engine.js` `PROBE_FW`.

The node **owns exactly two literal frame templates** and nothing else (contracts §3/§8, A6.3):
`$SFLASH,*` and `$PLAYX,0,*` (`engine.js`'s exported `SFLASH` / `PLAYX` constants) — plus the pre-config probe set above. `frames.cues` values
are **pre-composed `$PLAY` frames** (the compiler decides slot placement); the node writes them verbatim like
any bundle frame. Everything else — `head`, `spawn`, `revive`, `end`, `panic`, `team_flip`, `leds`, `gun`,
`headset` from the bundle, and the `tutorial{frames}` *message* — is written verbatim. Volume is MC's concern:
the head carries `$VOL,<80 indoor|90 outdoor>` (`compile.play_volume()`); the node merely **checks it is
present** and logs a warning if not. It never rewrites a frame.

`config.respawn.delay_s`/`type`/`gate` drive the respawn rule (§3.4, utility.md §4); `config.time_limit_s` drives
the HUD match clock and the local timed end (§3.9). `night` selects blackout defaults (`design/phone-hud.md` B4).

### 3.2 Tracking hp / armor / ammo / shooter

> **Three pools on the wire.** `$HP` carries `<hp>,<armor>,<shield>` and damage drains
> **shields → armor → HP**. The engine reads and persists `shield` (`engine.js`'s `$HP` handler and its snapshot).
> `hit_taken.dmg` is the drop in hp + armor + shield (`_hpTakePools`), so a hit the shield fully absorbs still
> produces a `hit_taken`. The HUD shows the shield as a bar when the game has one. The contract's `status` body
> lists hp and armor only. The phone's beat also sends `shield`, and MC does not read it. The node fills the shield
> itself with `$LIFE` writes (F348, below), and an IR `$SIR` function-11 event (P16) can raise it too. The open
> question is **§10-Q12**.

| frame | tokens read | engine effect |
|---|---|---|
| `$HP,<hp>,<armor>,<shield>,*` | hp, armor, shield | set pools; **if `hp==0 && alive && running` → death() (§3.4)** |
| `$LCD,<hp>,<armor>,<shield>,<slot>,<mag>,<reserve>` | hp, armor, slot (tok 4), mag (tok 5), reserve (tok 6) | set `hp`, `armor`; book the magazine and reserve on the frame's own slot token. An unsolicited `$LCD` does not move the trigger. A solicited reply can confirm an ALT slot (§3.2a). Also the **config/spawn echo** (§3.1, §3.10) and the `$QUERY` answer |
| `$ALCD,<mag>,100,<slot>,<reserve>,<heat>` | mag (tok 1), slot (tok 3), reserve (tok 4), heat (tok 5) | set `ammo`; **a decrement within a magazine = a shot → `shots++`** (§3.3); an increase = reload/pickup, ignored. A real round moves the trigger to its slot; the echo of the node's own `$AMMO`/`$WEAP` write moves nothing (§3.2a) |
| `$HIR,<sensor>,<ir_proto>,<shooter_num>,<shooter_team>,...` | tok 3 = shooter `player_num`, tok 4 = shooter team; **guard tok 2 ≠ `15`** (grenade/station beacon, not a hit) | latch `{shooter_num, shooter_team, at, ir_proto, sensor}` (§3.5). **Tok 1 is the SENSOR that caught the IR** — `0`–`3` are ALL HEADSET sensors (four of them; only `0` front and `1` back are bench-mapped), `4` gun body (§7r). Directional logic only holds at field distance — at point-blank the IR floods every receiver. **Tok 5 is the RAW magnitude, not the damage applied**: derive damage from the `$HP` delta. ⚠ The node read `ir_proto` from tok 1 until 2026-09-01, so every fact before then carries the SENSOR under the `ir_proto` name, with no version marker |
| `$VOLTS,...` | pack % (**provisional** token — tok 3 vs 4 unresolved, §10-Q4) | set `battery` (§5) |
| `$BUT,2,1` / `$BUT,0,1` | reload handle / trigger | RELOADING takeover (§4.5); a dead gun still reports the trigger, which is the scanner-respawn act (utility.md §4.1) |

Ammo is **observed**, never asserted — the gun is the source of truth for its own magazine. The node
does **not** simulate reloads; it reflects `$ALCD`/`$LCD`.

### 3.2a The ammunition rules (`app/src/ammo.js`, F259, bug 3)

`engine.am` owns these rules. The module header lists the public surface and the host members.

- **The shot account.** Per slot the node keeps `{mag, fired}`. A trigger press books a round at once, and any
  `$AMMO` the node writes restores `mag - fired`, so a write never hands back a spent round. Outside an echo window
  the gun's own `$ALCD` always re-seats `mag`. A press the gun never answers expires after `TRIGGER_NO_FIRE_MS`.
- **The echo window.** A real gun echoes EVERY `$AMMO` row the node writes as its own `$ALCD`, with that row's slot
  token and no button pressed (brx1's captures, 2026-10-02). So every write that carries `$AMMO` rows opens a window
  per slot (`acctWroteRows`): the spawn and revive bursts, the head, the stun restore, the reconcile re-arm, the F416
  re-send and the operator RESYNC GUN. The window restarts when the write lands (`restampEchoes`), because a long
  burst can outlast `ACC_ECHO_MS` (700 ms) before the gun reads it. It closes when the gun reports the number the
  node wrote, or at the deadline.
- **What an echo does.** A frame inside its slot's window at the written number is the node's own write read back.
  It is bookkeeping only: it books no shot, never moves the trigger, never moves the ALT pointer and never confirms
  an ALT swap. A frame for another slot inside its window books that slot's counts and moves nothing.
- **Refill or drop.** Only a write that carried a `$WEAP` for the slot has a reset echo above the written count, so
  only in such a window is a frame above that count dropped. After an `$AMMO`-only write, a frame above the
  written count is the gun's own news (a refill or a regen tick): it closes the window and books as an ordinary
  report. If an echo is lost, at most one round can be missed.
- **`$LCD`.** The magazine books on the frame's own slot token. Inside the slot's echo window, the HUD shows the account. Its slot token is the slot of the last shot, not the selected slot, so an `$LCD` never confirms or denies ALT (bench 2026-10-17).
- **ALT: the phone owns the swap** (Tony 2026-11-08). The gun's ALT is unbound (`$BMAP,1,98`, written in place of the
  head's `$BMAP,1,100,…`; Easy Reload's `$BMAP,1,97` stays), so the gun never swaps by itself. On ALT with two weapons
  the node moves the trigger slot at once, shows SWITCHING, holds the trigger (`$BMAP,0,98`) for the target slot's
  `$WEAP` tok15, then binds it (`$BMAP,0,<slot>`, `switchTick`). A second ALT inside the window retargets, and only the
  last target is bound. The gun itself adds a second edge (Tony 2026-11-09 keeps it, no extra writes): the first round
  comes at the later of the bind and the end of live fire plus the tok15 of the slot that fired, so after an AR round
  just before ALT the USP-S fires 850 ms after the AR release, not 500 ms after ALT (a private emulator of the stock image, 2026-11-09; bench SR21 owed, F668). The node plays the target weapon's ReloadPart3 sound (t33) as the swap sound. ALT on a stunned
  gun is a swap (F465); the stun's disarm keeps the trigger dead until its restore. From a held heavy, ALT goes to the
  loadout slot other than the one last on the trigger (`lastLoadout`). Every `$BMAP,0,<n>` the node writes (the head,
  the spawn and revive bursts, `trigger_live`, the cure, the operator resync, the relink) binds the slot the node holds,
  or 98 while a swap, a weapon delay or a phone reload holds the trigger (`_bindRows`). The relink always re-binds. A
  round from a slot the node did not bind logs `gun fired slot N, bound M` and re-binds; it never moves the HUD.
  **A swap during a reload is free, by design** (Tony 2026-12-30): the gun finishes its own reload, the trigger stays held until
  the refill, and the swap runs inside that time. A lever with nothing to reload in hand holds the trigger the same way while
  the gun reloads the weapon that fired last (`holdForGunReload`).
- **Reload and heat.** The lever cannot be unbound, and the gun's lever refills the slot that fired LAST, whatever the
  trigger is bound to (bench 2026-11-08, lv1-8). When that slot is not the slot in hand, the node reloads the slot in hand
  itself (F650), holding the trigger for the reload time, and puts the gun's refill of the other slot back with
  `$AMMO,<slot>,<count at the lever>,<reserve at the lever>,1` once it lands (decided at the lever). When the slot fired
  last is the slot in hand, the gun's own reload is right: the node books it and writes nothing. A magazine drop
  on any slot ends the takeover because the gun fired (§4.5).
  `$ALCD` token 5 is heat: OVERHEAT shows at 99 or more, and a dry pull on a locked weapon is not `no_fire`.

**The spawn shield fill (F348, F461).** In a shields game the spawn and revive bursts end with a `$LIFE` fill to the
ceiling. The fill stays pending until the first `$HP` that carries a shield; there is no time limit. While it is
pending:

- A hit is measured from the full shield when the frame shows the full shield took damage: the shield rose with a
  damaging `$HIR` word that no `$HP` has paired inside 1000 ms, or health or armour fell, or no pool rose and the
  word's magnitude fits the full shield better. Otherwise the fill stays pending.
- The pool repair and an overshield grant count the shield as full, so a grant builds on the full shield.
- A panic, the match end, a death or an overshield grant's absolute pool write ends the pending fill.

### 3.3 Emitting Events (contracts §4)

The engine emits **only node-observable facts**, handed to Transport. Two classes:

**Persisted facts** (queued in the ring if the LAN is down — §3.7; carry `Envelope.seq` + `match_id`):
- **`hit_taken`** — on a `$HIR` (tok 2 ≠ 15) that drops `$HP`: `{shooter_num, shooter_team, dmg, ir_proto, sensor}`
  (dmg = the hp+armor delta the hit caused), plus `weapon_id` when the shooter's weapon resolves (§3.5, S56).
- **`death`** — on `$HP→0` (§3.4): `{shooter_num, shooter_team, desync?}` from the latch (§3.5) —
  `shooter_num: 0` when the latch is older than `DEATH_LATCH_MS` (environmental / unknown), and
  `desync: true` when the `$HP,0` was learned out of band — inside a rejoin reconcile or a lobby/armed
  resync (§3.10) rather than from a live hit sequence. A zero that answers the node's own `$LIFE,0,0,0` probe
  (F264) is a desync death too, unless a damaging `$HIR` word that no `$HP` has paired arrived inside 1000 ms:
  that zero is a live kill. `$QUERY` answers with `$LCD`, never `$HP`, so a `$QUERY` opens only the `$LCD`
  reply token, and an `$HP` inside its window is the gun's own report (a hit).
- **`respawn`** — on local revive (§3.4); `station: <id>` when a scanner station revived the player (A13.2).
  `resync: true` is a **legacy flag**: the retired live-reconnect resync set it; the reconcile that replaced it
  (§3.10) re-arms without emitting a respawn.
- **`team_change`** — `{tid}` when this gun moved to another team mid-match (infection, §3.4).
- **F289:** a `respawn` or `team_change` carries `protect_ms` when the phone still owes the write that ends spawn
  protection (`engine.js _protectOwedMs`: the profile's `protect_ms`/`station_protect_ms`, else
  `SPAWN_PROTECT_MAX_MS`, at least 1). It is sent at once, so MC knows of the window even if the phone dies inside it.
`shooter_num` **0 is reserved** (contracts A5.1): never a player — a tutorial-armed gun, a stale latch, a
desync. Players are 1–63.

Every persisted event carries **`match_id`** (from `start`, contracts A4.3). **Before a `start` is
known the node emits no persisted events** — hits taken in a tutorial or a pre-start lobby are not match
facts. `t = synced_now()` (contracts §7). Idempotent by `(node_id, seq)`.

**Live-only** (never queued, never persisted, **no `seq`**; sent only while connected):
- **`status`** — every `STATUS_HEARTBEAT_MS` (2000): `{match_id?, hp, armor, ammo, alive, shots,
  deadline_s?, battery, fw?, arm_state, t_minus_ms?, synced, dropped?, preflight}`. `arm_state ∈
  idle|connected|kitted|lobby|armed|live` (the §3.8 game phase — **orthogonal** to link state); `t_minus_ms`
  only while ARMED; `deadline_s` = seconds left on the respawn timer when DOWN; `preflight` = `{ssid_ok,
  mc_reachable, auto_join_ok, cellular_off, dnd_on, phone_batt, screen_on, foreground, gun_linked, headset_ok}` (§5).
  `protected: true` (F289) rides while the protection write is still owed; absence clears it. `transport` (F309) is
  the phone's own connection claim, restated every beat; the bind rule is contracts §5d.

**The `shots` counter rule** (contracts A4.4): `$ALCD` token 1 is the magazine count. A **decrement** (within
one magazine) adds `prev − new` to `shots`; an **increase** (reload, pickup, respawn refill) is ignored and
resets `prev`. `shots` resets to 0 at `startAt()` and rides `status`; MC diffs it. `$ALCD` was seen counting
36→0 shot-by-shot in every live run (exp-log 2026-08-25), so the counter is exact for automatic fire.
A frame inside an echo window, and the magazine on an `$LCD`, books no shot (§3.2a).

### 3.4 Own-death detection + local respawn

- **death():** `$HP→0` while alive+running → `alive=false`, `deaths++`, `deadAt=synced_now()`, read the
  §3.5 latch **only if it is fresher than `DEATH_LATCH_MS` (2 s)** — the killing `$HIR` arrives in the
  same millisecond as `$HP,0` (§7q), so an older latch means the death had another cause → `shooter_num: 0`.
  Emit `death`, HUD flips to DOWN (§4.5). The killed-by line resolves `shooter_num` through `roster` to a
  display name; 0 or an unknown number falls back to the team or "DOWN". **No frame is written to the gun on
  death**, except one `$PLAYX` that stops the low-health loop when it played this life (F149). The firmware handles its own down-state; the node only *observes* it, then paints the headset
  out-blink from `bundle.headset.death` (A11.6). A dead gun cannot fire (§7q), so the HUD's DOWN state is
  physically true.
- **Infection (`config.mode == "infection"`):** a killed human, on death, writes
  `frames.team_flip[<infected tid>]` verbatim, emits **`team_change{tid}`**, flips its own HUD identity
  chip to the infected team and plays its own `infected` cue (A11.4), then runs the normal respawn timer →
  `frames.revive`. Node-local; works offline. A mid-match `$TID` write **flips hit resolution immediately**
  (bench 2026-08-25 §7r; the LED repaints at respawn).
- **respawn:** the 250 ms tick (`app.js`). `respawn.type=="auto"`: when `now − deadAt ≥ delay_s`, write **`frames.revive`**
  verbatim (`$SPAWN,,` + loadout-correct `$AMMO`), set `alive=true`, refill HUD caps, emit `respawn`.
  `type=="scanner"`: revive only when the player's team **respawn station** is present (utility.md §4.1) and the
  gate (`trigger` = a pull on the dead gun's `$BUT,0,1`; `presence` = dwell) is met; the DOWN screen walks the
  player through it (§4.5). `type=="none"`: stay down (LMS). Respawn math uses **synced time**.
  **A49 (2026-09-19):** with `respawn_profile` in the bundle the node writes `respawn_profile.revive` for a timed
  revive (trigger held, `trigger_live` at `trigger_ms`, `spawn_protect_off` at `protect_ms` when that is above 0, both measured from when the revive burst is sent, not when it is queued (F493). A queued life burst is never dropped, and a zero pool read while it waits is not a death. `LIFE_BURST_HOLD_MAX_MS` caps the wait, and the spawn read-back waits for a queued burst) and
  `respawn_profile.revive_station` for a station revive (contracts §4). **The gun's spawn wait:** after every `$SPAWN` the
  gun ignores the trigger, ALT and the lever for 1.5 s, and each `$SPAWN` restarts it; a full-auto slot's first round
  comes one t14 later (a private emulator of the stock image, 2026-11-09; bench SR23 owed, F668). So a respawned player
  fires no sooner than 1.5 s after the spawn, whatever the weapon delay, and a lever in that time refills nothing. The T-0 spawn writes `respawn_profile.spawn`
  (no protection, trigger live) after one live `sir_pool` take at T-3. A shot never ends protection on this path.

### 3.5 Shooter identity from `$HIR`

`$HIR` token 3 = shooter **`player_num`**, token 4 = shooter **team** — both always present, both
hardware-verified in both directions (protocol §7q). Latch `{shooter_num, shooter_team, at}` on every
valid `$HIR` (tok 2 ≠ 15); at death read the latch iff `now − at ≤ DEATH_LATCH_MS`, else report
`shooter_num: 0`. The death's shooter is the last DAMAGING hit within `DEATH_LATCH_MS`, and the raw latch only when none is (F354): a word
whose cell in this bundle's `$SIR` table has a no-pool function (`_SIR_NO_POOL`: the fn-23 Haze, or the stun's fn-23 EMP) never takes the kill. **[A65] Team-only credit (F354, Tony 2026-09-25):** when the damaging hit was lost and the killing source is a no-pool word (the lethal drop's `hit_taken` was booked to it, or no hit was booked and only that raw latch is fresh), the death names that word's TEAM and no player: `shooter_num: 0`, `shooter_team` = the word's team, `credit: "team"`. The DOWN screen reads KILLED BY <TEAM> (`killedBy` = `{num: 0, team, name: null, teamName, teamKey, teamOnly: true}`), and the S57 callout is a bare DOWN. A word from our own team, from a tid that is not on this match's roster (`config.teams`), or any word in FFA, credits nobody (`shooter_num: 0`, no `credit`, KILLED BY UNKNOWN). Otherwise attribution is **exact**, with no heuristic. The node still
**never computes its own kills** — a kill you score is invisible in your own stream; only the *victim* reports
it (§3.6). The `roster` turns a number into a name for the HUD; an unknown number is still reported verbatim.

**Own shot (F438, bench 2026-10-02).** A `$HIR` whose shooter id is this player's own `player_num` is a self-hit
(a round that bounced off a wall into the shooter's own headset). One `$LIFE` gives back what the paired `$HP`
took. A lethal self-hit revives at once, with a drain that leaves the pools the hit left. A self-hit books no
`hit_taken`, death, score, cue or recap entry.

**The per-life damage ledger (S56 "what hit me", contracts A52).** HUD information only: no game rule reads it.
- **Weapon naming.** The latch also holds `$HIR` token 5. The node matches it against the shooter's roster
  `weapons[].hir` first, then against the catalogue as a pickup (the shooter's own ids left out). Two or more
  candidates are `ambiguous` and never guessed: the row is unclaimed and `hit_taken` carries no `weapon_id`.
- **Taken.** Each `hit_taken` books its `dmg` against the shooter's `num`. The second word of a dual-emitter shot
  (same `shot_group`) adds damage and not a hit. A poison tick books against the poisoner with no weapon row.
- **Dealt.** Each `feedback{kind:"hit"}` books against the victim, with the weapon named from the catalogue. A
  relay with no `shot_group` pairs a two-word shot by time (`DUAL_RELAY_MS`, 150 ms), only while this gun's active
  weapon is a two-word one.
- **`state().life` and `lastLife`.** Each is `{taken[], dealt[], takenTotal, dealtTotal, dealtPartial}`, rows sorted
  by `dmg`. A new life (spawn, revive, infection flip, match end) resets `life`; a death snapshots it as `lastLife`
  until the next death or the match end. A late relay books to the life its `t` falls in, or is dropped.
- **`dealtPartial`** is true while MC's relay may still be catching up: the link dropped during that life, or (for
  `lastLife` only) the death was under `DEALT_GRACE_MS` (2000 ms) ago.
- **The death screen's fields (2026-09-23).** Each life also carries `shots` (rounds the gun reported leaving while
  alive), `kills` (MC's kill confirms, booked by their `t` like a dealt relay, before the stale-cue age gate),
  `aliveMs` and `finalHit` `{num, dmg, sensor, crit, dot, weapon}`: the last hit booked, or the poison tick. A weapon
  row carries `pickup` when the catalogue named it, and an ambiguous row carries `names`, one row per candidate set.
- **What the DOWN screen shows** (`app/src/hud/deathscreen.js`, Tony 2026-09-23: "what were we killed by and just a
  few callouts"). The killer (a skull icon and chip) and the killing weapon, with PICKUP, CRIT, "A / B" for two
  candidates, or POISON; no damage number, because the killing hit is capped by what the player had left. Then up to
  four callouts, numbers and icons: taken, dealt, kills, time alive. A callout with no value is not drawn: no damage
  booked, no dealt relay, or no kill confirm while a relay may still be missing. While `dealtPartial` holds, dealt and
  kills are drawn greyed with an out-of-sync icon, never "N+". The killing weapon is shown only when the final hit
  belongs to the named killer. MC's board stays on screen off the link with a short age tag, never as current.

### 3.6 Kill feedback is MC-driven — do NOT detect own-kills

**Hard boundary (ADR-0001).** In a BLE-armed game the gun does **not** self-fire the green sight; it
emits **no shooter-side kill event** (exp-log D4). The node therefore **cannot and must not** try to
detect that *it* killed someone. MC knows *exactly* who the killer is (victim's `shooter_num`), so
`feedback{player_id, kind, t, cue?, medals?}` is targeted, never guessed (contracts §5):

```
feedback(kind):  $SFLASH,*  →  write cues[kind] verbatim (a pre-composed $PLAY frame, A6.3)
                 + leds[kind] (A11.3); medals play back to back INSTEAD of the kill line (A11.4, A61; docs/announcer.md)
```

The hook is **best-effort**: no local game logic ever depends on receiving it. The node **ignores a
`feedback` or `alert` whose `t` is older than `FEEDBACK_MAX_AGE_MS`** so a late flush never flashes a sight
minutes after the kill. The node fires every event its **own** gun can witness itself (hit_taken, died,
respawned, healed/armour_up/shield_up, low_health, the clock callouts `time_60/30/10`, the extraction ladder,
its own infection turn) from the bundle it holds; MC pushes exist only for facts no single gun can know
(A11.4/A11.5).

**Field reality (A4.8):** on a large park the victim's report and MC's `feedback` both need the LAN, so the
green sight and live K/A/ACC fire only in **coverage zones** and at recap. The HUD's K/A/ACC stay **"—"**
until MC pushes them (`score`, `welcome.node.score`); the node never computes them.

### 3.7 Autonomy — the whole loop runs with the LAN down

With **no Transport connected**:
- arming still works: the node **persists its whole context** — `player`, `team`, `roster`, `config`,
  the `FrameBundle`, the pending `start` (`match_id`, `go_live_t`, `seq`, `countdown_s`), its clock offset
  **and its combat state** (`alive/hp/armor/shield/deadAt/killedBy`, S7.1) — so a power-cycled phone rejoins
  the same game without MC in range (M-START E1);
- damage/death/respawn/battery/timed-end all run off BLE frames + synced time alone;
- persisted events **queue** in the bounded persisted ring (`transport/ring.js`) and flush as `event_batch` on
  reconnect; the Transport consumes MC's **`ack{seq_hi}`** to prune the ring;
- on any (re)connect the node sends `hello{…, gun: {name, tail, fw?}, seq_next}` and MC's **`welcome`
  re-hydrates everything** (contracts A4.5/A5.5). **Hydration is resolved by the gun**: `gun.name` is the full
  advert name and `tail` is parsed from it — **never from the platform `deviceId`** (iOS gives a UUID). So a
  **hot-swapped** phone with a brand-new `node_id` is hydrated on its very first `hello`; `score?` seeds its
  HUD D/K/A. The node adopts `next_seq = max(own, seq_hi+1)`. After hydrating, the node **re-sends
  `ack_config`/`ready`** if its own state says they were sent but MC's returned context doesn't reflect them;
- only two things degrade: MC `feedback`/`alert`/`score` (no sight flash, stale board) and cross-player HUD
  stats.

The node **never blocks** on the LAN. Start uses the pre-shared `go_live_t`, end uses
`go_live_t + time_limit_s` (contracts §7 / M-START), so neither T-0 nor T-end needs a signal.

### 3.8 Lifecycle (contracts §6) → engine states

```
IDLE ─setGun─► CONNECTED ─assign─► KITTED ─[ready-up; all-ready → config(bundle)]─► LOBBY ─start(seq,go_live_t)─► ARMED(countdown)
                                      ▲                                                                                │
                                      └──── end / recall / panic / local time-expiry ◄──── LIVE{ALIVE ⇄ DOWN} ◄──── T = go_live_t ────┘
```

**IDLE = no gun; CONNECTED = gun, no player; KITTED = gun + player, no game on the gun.** A finished, recalled
or panicked match returns to **KITTED** (contracts A5.9) — the player is still kitted; a rematch is a new
`config` push → LOBBY. `DISCONNECTED` (WS) is orthogonal, and so is the BLE link (§3.10) — a node can lose
either in any phase and keep running. Control meanings (contracts §5, A5.9 — `pause` no longer exists):
- `control{cmd:"recall"}` **stops a LIVE (or ARMED) game** → write `frames.end` (+ `cues.game_over`) → KITTED;
- `control{cmd:"end"}` is the normal match end (same teardown) → KITTED;
- `control{cmd:"panic"}` → write `frames.panic` (`$CLEAR,*` then `$SP,99,*`) → KITTED;
- `control{cmd:"abort_start", seq}` cancels a *pending* countdown (by `seq`) while ARMED → LOBBY (the
  gun still holds `head`). If the node is **already LIVE** for that `seq` it behaves as `recall` → KITTED;
- `end`/`recall` received in KITTED/LOBBY: write `frames.end` iff a bundle is held (LOBBY), → KITTED.
LIVE also ends with **no MC command at all** on local time-expiry (§3.9). A new match, a match end and a panic
each clear an in-flight reconcile (§3.10) and end any tutorial.

### 3.9 Local time-expiry match end (the timed end, symmetric to the timed start)

While LIVE the engine holds `go_live_t` and `config.time_limit_s`; when

```
synced_now() ≥ go_live_t + time_limit_s * 1000   (contracts §7 synced time)
```

the node ends **its own** match locally: write **`frames.end`** verbatim, then play **`cues.game_over`** (the
`frames.end` `$SPAWN` voice is already muted by its `$PLAYX,0`), stop the loop, LIVE→**KITTED** — exactly the
teardown a `recall`/`end` would have driven. An `end`/`recall` that arrives earlier still ends the game;
whichever comes first wins (idempotent teardown). Frag-limit / survival ends are MC-broadcast `end`s and only
reach nodes in coverage. `time_limit_s == null` (full-coverage venues only) means **no local expiry**. The
node also fires its own `time_60/30/10` callouts and, in extraction, `raid_ending`/`raid_over` from this clock
(A11.4). ⚠ The composed time-expiry flow has not been run on hardware (FOLLOWUPS).

### 3.10 BLE reconnect — reconcile from persisted state, never guess (S7.1, contracts A6.8)

**The node persists and restores combat state.** `_save`/`_load` carry `alive/hp/armor/shield/deadAt/killedBy`
and a running stun and poison stack, as time left, across an app kill (2026-09-04). Restored absolute times are rebased whenever the MC clock offset steps after the load (`_clockRebase`). After a reopen the node already KNOWS its real pools, so it does not have to
probe the gun to reconstruct them. This closes a real cheat: before persistence a rejoin defaulted
`alive:false/hp:0`, the recovery `deadAt` stamp booked a death, and auto-respawn healed to full — a free
respawn on demand (force-close at low HP → reopen → full HP). Found on hardware, Tony 2026-09-04.

**A LIVE reconnect RECONCILES (a disarmed window); it never re-arms blind and never infers death.** On a BLE
reconnect while `live` the node opens a `reconciling` window of `RECONCILE_MS = 3000` (`rc.begin()`):
- **Disarm** at once — `$AMMO,0,0,0,1` on both slots — so the gun cannot fire while state settles. The
  deliberate 3 s hold is itself an anti-cheat: restarting to escape or heal is slow and pointless, while a
  genuine app crash costs 3 s (Tony's call, 2026-09-04).
- **Keep the restored pools** — nothing that changes hp/armor is written.
- When the window elapses, `rc.end()` **re-arms only if alive**, to the live counts snapshotted at
  `rc.begin()` (the spawn `$AMMO` row only for a slot never counted this life; F164), and
  **never writes `$SPAWN` or `$PSET`** — so a rejoin can never heal. Down → stay disarmed and down, awaiting a
  real respawn on its true `deadAt` timer. The re-arm opens the echo window on every slot it writes (§3.2a).
- **Nothing goes to a dead link.** If the link dropped again inside the window, `rc.end()` writes nothing; the
  next relink's `begin()` reconciles afresh.
- **A stun holds through the window (F459).** `begin()` does not end a running stun, and its deadline survives the
  relink. While the stun runs, `rc.end()` writes no `$AMMO` re-arm; a heavy on the trigger goes back on it at zero
  charges, and the stun's expiry restore re-arms the gun. A stun that expires inside the window defers its restore
  to `rc.end()`, which then re-arms once for both (§3.12).
- **No death is inferred.** A missed death is booked only from POSITIVE evidence: a real `$HP,0` / `$LCD` line
  arriving mid-window is trusted verbatim → DOWN + `death{desync:true}` (credited to a latched `$HIR` within
  `DEATH_LATCH_MS`, else `shooter_num:0`) with the true respawn timer.

A new match, a match end, and a panic each clear an in-flight reconcile; auto-respawn, the recovery `deadAt`
stamp, scanner-revive, and reload takeover are all gated off while `reconciling`. `state().reconciling` drives
the HUD's RECONCILING takeover (§4.5), and no trigger pull is asked of the player. **Validated on hardware
2026-09-04:** shot to HP 29, force-close, reopen → held at 29, takeover shown, gun re-armed, no heal
(experiment-log). Every reconcile action is logged.

**The module.** `app/src/reconcile.js` owns the window: `RECONCILE_MS` and the `Reconcile` class, which the engine
holds as `engine.rc`. Its entry points are `begin()`, `end()`, `tick(now)`, `clear()` and the F416
`holdSpawnCheck(c, askAfterMs)`. Engine code does not read the window raw. It asks a named question: `active`,
`ownsRearm`, `infersNothing`, `disarmed` or `outOfBand` (the header says what each one guards). `window` is the
`{since, ammo}` record or null; its setter refuses a window with no numeric `since`. `engine.reconciling` is a
get/set view of `rc.window`.

**LOBBY / ARMED reconnect (and resume) just re-write the head.** There is no live state to reconcile, so the
node re-applies `frames.head` (`_beginResync` for those phases) and the scheduled T-0 spawn runs as normal.
Config survives a BLE drop but is wiped by a power-cycle (§7r), so the head re-write is what restores a
power-cycled gun. The old trigger-first evidence protocol (A6.6) survives ONLY here.

**Why the reconcile never blind-writes `spawn`:** (1) the head's first echo is `$LCD,0,0,0,0,0,0` on a healthy gun
(bench 2026-08-25), before its slot-0 `$ALCD` — it cannot reveal a death; (2) `$SPAWN` is a full heal + refill. Persistence removed the
NEED to probe, so the evidence protocol was retired for the live path — it mis-concluded "dead" on reconnect
and let auto-respawn heal.

**Known limitation — gap-death re-arm (FOLLOWUPS S7).** If the gun DIED while the app was closed and does not
re-report `$HP,0` on reconnect, the reconcile trusts the restored "alive" and re-arms it. The firmware itself
gates firing on a truly-dead gun, so this favours no cheat, but the HUD would read alive until the gun
re-announces.

### 3.11 App lifecycle: foreground, screen-on, mount

The engine is **JavaScript timers in a webview**. The T-0 arm, the respawn tick, the timed end and
the outbox drain all stop the moment the app is backgrounded or the phone locks. Keep-awake prevents
auto-lock; it does not stop the power button, an incoming call, or the OS reaping a backgrounded
webview. On iOS the `bluetooth-central` background mode keeps CoreBluetooth delivering — **but the
webview's JS still freezes**. Therefore:

- **Hard requirement: the phone is mounted and the app is foreground with the screen on during
  ARMED/LIVE** (README §6, A4.11). A rail/forearm **phone mount** is a hardware deliverable; the HUD is
  designed for a mounted phone read at arm's length.
- **Platform:** Capacitor keep-awake + max brightness while ARMED/LIVE; an **Android foreground
  service** so the OS doesn't kill the process; iOS `UIBackgroundModes: bluetooth-central`. Both applied by
  `app/scripts/*-setup.sh`, never hand-edited in the generated projects (§8).
- **Resume → reconcile = `resumeSchedule()`** (M-START). On `appStateChange(active)` / `visibilitychange` /
  relaunch / hot-swap the engine **first settles the BLE link (§3.10)** — a live relink opens the disarmed
  reconcile window, a lobby/armed relink re-writes the head; neither blind-spawns — then reconciles against
  `synced_now()`: missed T-0 → the M-START E5 grace / hot-join path; a respawn due while suspended →
  `frames.revive` now; match expired → `frames.end` now (→ KITTED); then flush the outbox. Logged
  (`resume_reconcile`).
- **Unknowns.** Whether BLE notifications queued while the JS was frozen are **delivered on iOS resume**
  (or dropped) is UNKNOWN (Q10). An incoming **phone call foregrounds the dialer** on both platforms — the
  muster checklist puts phones in **Do-Not-Disturb** (`preflight.dnd_on`).
- **Tell MC.** `status.preflight.screen_on` / `foreground` flip to false the instant the app is backgrounded.

### 3.12 Host-driven stun (EMP) — the node disarms, the node restores (F15, contracts A20)

The gun does not stun itself. The chain the bench proved: a **proto-8 IR word** → the victim's `$SIR,8,0,,23` row
(fn 23 is a **status** function: `$HIR,…,8,…` fires, no pool moves, **no `$HP` follows**, and the victim's shots miss
until the gun recovers by itself; F253 replaced fn 24, which left a phantom `$HIR` every 5 s) → the node writes
`$AMMO,<slot>,0,0,1,*` for every live slot → the node restores when its timer runs out. MC ships the fn-23 row only
under **`config.stun`** (`{duration_s?}`, default 10 s); without it the stock `<8,0>` row is the **charge rifle's
plain damage**, so the node's rule is gated on the config too — a plain charge-rifle hit must disarm nobody.

| rule | engine (`engine.js _stun` / `_stunRestore`; `stage.py` mirrors) |
|---|---|
| trigger | `$HIR` tok 2 = `8`, only while LIVE + spawned + alive + not tutorial + `config.stun` present. The shooter is still latched (§3.5) |
| disarm | one write: `$AMMO,<slot>,0,0,1,*` per slot the bundle's spawn frames load (0, and 1 when a secondary exists). `moment {kind: stunned, data: {ms}}`, presentation hook `stunned` |
| the restore counts | snapshotted AT the stun: the shot account's mag (`am.liveAmmo()`, §3.2a) + the last reserve per slot, else the frame's spawn values for a slot that never fired. **Never the frame's for a slot that fired** — a re-push refills (F87) and a stun is not a reload |
| extend | a second EMP inside the window pushes `until` out to a full window from now and writes nothing — no second disarm, never a double restore |
| expiry | `tick()`: `$AMMO,<slot>,<mag>,<reserve>,1,*` per slot from the snapshot, once, with an echo window per row (§3.2a); `moment stun_over`, hook `stun_over`. A link that is down at expiry gets no write (the relink reconcile re-arms, §3.10). A stun that expires inside a reconcile window writes nothing then: the window's end re-arms once. A relink never ends a stun early, and a window that ends inside a stun arms nothing (a heavy on the trigger is re-equipped at zero charges; the expiry restore writes its charges) |
| death | cancels with **no write** — `frames.revive` carries its own `$AMMO`, and `_revive` resets the per-slot counters as always |
| rejoin | the stun deadline survives a relink: `begin()` does not end it. The stun ends at its expiry, or at the window's `end()` if it has already expired by then. A window that ends inside a running stun arms nothing (a heavy on the trigger goes back on it at zero charges, and a lost write of that equip is not retried once the stun has ended). The re-arm uses the live counts snapshotted at `begin()`, the spawn row only for a slot never counted this life (F164) |
| `$ALCD` while stunned | ignored — a gun that cannot fire has no shot to count, and if the gun echoes our `$AMMO,0` (hardware-UNVERIFIED) that echo must not become the count we restore |
| state | `state().stunned = {until, leftMs}` (null when not stunned) for a STUNNED takeover; persisted in the O9 snapshot as the time left and the raw save time. A restart restores the stun while time remains. An expired stun restores nothing, and the relink reconcile re-arms |
| wire | nothing: a status row moves no pool, so no `hit_taken`; MC does not learn of stuns today (open) |

The **source** is a catalog matter, not a node one: any `$WEAP` with t3 = 8 fires the word (the charge rifle keys `<8,0>`
today, so under `config.stun` it stuns and deals no damage — `validate()` says so), or a proto-8 station. The native
firmware stun is not relied on (2/5 singles, lasts until death).

### 3.13 The match result (contracts A24) — pushed, never inferred

The end of a match is two facts on the node. **"It ended"** is local (§3.9) or an `end`/`recall`. **"How it
ended"** only ever comes from MC as a **`result`** envelope: `outcome` is already computed for THIS recipient
(`win`/`lose`/`draw`/`undecided`), with the winner, every player's `ScoreRow`, team totals, honors and
possession. The engine stores it as `state().result` (null until it arrives), folds `outcome`, `team_scores`,
`best_streak`, `medals` and its own hill hold (`this.hold`) into the `onEnd` history entry, and accepts a
`result` for the CURRENT `match_id` only (a stale one is logged and dropped). `welcome.node.result` hydrates it
on a rejoin during recap. **Rule:** no code path on the node may write WIN or LOSE from the absence of a
message — a `victory` cue that never came means "lost" and "out of coverage" identically. The FINAL RESULTS
screen (§4.4) shows "RESULT PENDING" beside the sync track until the push, which MC sends only at the release
(A81: every phone and control hill in, or FINALISE; A83: or 120 s after the whistle), and "MC NOT REACHED · SEE MISSION CONTROL" once the
settle window (30 s) passes with no MC link and no link since the whistle; it is mode-aware from `result.mode`/`win_by`, with a TEAM view
(totals + each team's players) and a PLAYER view (the leaderboard), medals and best streak from the rows, and
never hard-codes a cell set. `OK` leaves it (`ackEnd`); a `RESULTS` button on the MATCH COMPLETE screen and a
`HISTORY` list (per session, from `localStorage['brx.history']`) reopen it. A83: after the release MC may re-send `result`
for the same match when a late sync changes it, and sends none to a phone that still owes facts for it (the phone stays
on RESULT PENDING until its queue drains). The phone decides what to show: RESULT UPDATED only when it already
held a result for that `match_id` whose `winner` or `outcome` differs.

### 3.14 Background log sync (contracts A25) — game sync has priority

`pull_log` is answered by the node only when **not ARMED and not LIVE** (F731: LIVE with a locked gun is allowed) and **`ring.pending() === 0`** (no
unacked fact in the store-and-forward ring, §5a). Otherwise the request is parked and retried on a 5 s → 60 s
backoff until it can be served; a reconnect re-sends `log_offer` so MC asks again. The upload is the existing
`log_offer` + `log_data` chunk stream (≤ 48 KB), one chunk in flight, the next only after the socket buffer
drains, so a log never delays a fact. The phone keeps `uploadedThrough` (the log line count MC has) and a
later pull sends only the tail. The debug panel's SHARE LOG stays as the manual route.

### 3.15 Node-driven recoil (the accuracy ceiling/floor is ours) — S42, F230

F230 (bench 2026-09-17) found the native `t21`→`t22` accuracy walk works on only one of three guns, so it is not a
usable balance lever. Every weapon ships `t21 == t22 == 100` (walk off) and the node drives the absolute `$TMP`
t4 modifier instead, from the shot stream it already watches — a mag decrement on the active slot in `ammo.js` `onAmmo` —
never from a timer that guesses whether the trigger is down. `resolve()` never reads the `recoil` block
(`test_range_and_recoil_are_declared_not_wired`).

**F259 (bench 2026-09-18): a short ladder of STATES, not a per-shot walk.** Accuracy is CRISP, then DEGRADED once
the burst reaches `after_shots` rounds, then HEAVY once it reaches `after_heavy`. The trigger going quiet for
`settle_ms` puts it back to crisp in one step from wherever it got to, because the player releases once. **The
property to protect:** the number of t4 writes follows the number of STATE CHANGES and never the number of rounds —
at most three a burst (two down, one back), where the old ladder cost about twenty. A t4 write does not reset the
magazine or reserve and survives `$WEAP`; `$SPAWN` clears it (bench 2026-09-18).

**S54/F268/F280 (Tony, 2026-09-23): the rungs are keyed off ROUNDS PER TRIGGER PULL, scaled by calibre, not off
the ladder's own depth or the magazine size** — the rule and why it changed are `docs/weapon-design.md`'s Balance
rules table, row 1. A weapon dealing the engine's reference damage (8, the Assault Rifle, SMG and Energy Rifle)
fires 5 clean rounds and degrades on the 6th, then 3 more clean rounds and goes heavy on the 9th; a weapon with a
different `dmg` scales both counts by `8 / dmg`, so bigger rounds kick in sooner. `crisp` and `heavy` are still
each weapon's ceiling and floor and `degraded` is still the midpoint rounded down, so a weapon's ceiling and
floor keep their old identity even though the rungs between them no longer do.

**Reset on trigger release, while still CRISP (bench-provisional).** The gun streams a `$BUT,0,0` release edge
every time the trigger comes up in app mode. While the weapon is still crisp that is direct evidence the burst
has stopped, so the round count clears there and then, at no cost in writes, rather than waiting out `settle_ms`
for a count that was never going anywhere. A DEGRADED or HEAVY weapon does NOT restore on release: recovery still
needs the settle clock's quiet, in one write, because a release only proves this pull has ended, not that the
player has stopped shooting for good. The settle clock still clears the round count on its own as a fallback, so
a dropped release edge never strands a stale burst. Not yet bench-proven: confirm no `$BUT,0,0` is lost under
full auto, and that it arrives in order against the `$ALCD` stream it races.

**Legacy rows below are DERIVED.** `weapons.json` may now optionally carry the six explicit ladder fields
`{crisp, degraded, heavy, after_shots, after_heavy, settle_ms}` (S54); rows that omit them derive `crisp`/`heavy`/
`settle_ms` from `{ceiling, floor, recover_ms}` and `after_shots`/`after_heavy` from rounds-per-pull as above
(`per_shot` no longer sizes anything). Both S54 judgements are now settled: the SMG, the Suppressor and the
Stinger floors are UP at 60 (Tony, 2026-09-18, kept 2026-09-23), and the doubling that had no evidence behind it
is replaced outright by the rounds-and-calibre derivation (F280). The Burst Rifle carries NO recoil at all: it
is a one-press burst trigger and cannot be held in full auto, so it ships flat (`ceiling == floor == 100`,
`per_shot 0`), the same as every other weapon that cannot degrade.

**The Assault Rifle and the Suppressor are the two explicit exceptions.** The rules, the dates and the duels
that forced them live in ONE place, `docs/weapon-design.md`'s Balance rules table (rows 3, 11 and 12); this
section holds only what the engine does with them. The Assault Rifle declares `degraded: 70`, `heavy: 45` and
an explicit `after_heavy: 7`. `after_shots` still derives to 6 from the reference damage, so a controlled burst
of at most 5 rounds never degrades, and full auto goes heavy on round 7, not the derived round 9. The
Suppressor declares `heavy: 70` (not the 60 floor); `degraded` derives between `crisp` and that `heavy`, to 85,
and `after_shots`/`after_heavy` derive off its own `dmg` as usual.

| weapon | crisp | degraded | heavy | after_shots | after_heavy | settle_ms |
|---|---|---|---|---|---|---|
| assault_rifle | 100 | 70 | 45 | 6 | 7 | 600 |
| burst_rifle | 100 | 100 | 100 | n/a | n/a | n/a (no recoil model: flat) |
| smg | 100 | 80 | 60 | 6 | 9 | 600 |
| suppressor | 100 | 85 | 70 | 7 | 10 | 600 |
| energy_rifle | 100 | 85 | 70 | 6 | 9 | 600 |
| force_rifle | 100 | 80 | 60 | 5 | 8 | 600 |
| stinger | 100 | 80 | 60 | 4 | 6 | 600 |
| toxin_rifle | 100 | 82 | 65 | 7 | 10 | 600 |

**Absent explicit keys derive** (`weapons.json` legacy rows still ship `{ceiling, floor, per_shot, recover_ms}`):
`crisp` ← `ceiling`, `heavy` ← `floor`, `degraded` ← the midpoint rounded down, `settle_ms` ← `RECOIL_SETTLE_MIN_MS`
or `recover_ms`, whichever is longer. `clean` (the clean rounds before a rung) ← `max(2, round(5 * k))`,
`after_shots` ← `clean + 1`, and `after_heavy` ← `max(after_shots + 1, clean + round(3 * k) + 1)`, where
`k = 8 / dmg`. A ladder too short to split in two (`degraded` equal to either end) collapses back to ONE step,
because a second write that sends the value the gun already holds wastes BLE traffic.

| rule | engine (`app/src/engine.js` `_recoilArm`/`_recoilStep`/`_recoilTick`/`_recoilFlush`/`_recoilWrite`/`_recoilVerify`) |
|---|---|
| arm | on spawn, revive and a confirmed weapon swap, to the ACTIVE weapon's declared `recoil`; `value` starts at `crisp`. Absent `config.recoil` (default) or an explicit `true` arms it; `config.recoil === false` never arms. A weapon that cannot degrade (`floor == ceiling`, most of the catalogue) or carries no `recoil` block arms NOTHING |
| step down | the BURST decides the state, never the state before it: `after_shots` rounds make it DEGRADED, `after_heavy` rounds make it HEAVY, and one frame reporting several rounds at once (a run of lost `$ALCD`) lands on the rung those rounds earned in ONE write. Both steps land during the burst, with the trigger still down |
| step up | `settle_ms` of quiet (`RECOIL_SETTLE_MIN_MS` floor: 600 ms, so a gap between two rounds can never read as the player lowering the weapon) puts it straight back to `crisp` from either degraded state, in one write. A trigger release ($BUT,0,0) while still CRISP also clears the round count, at no cost in writes (S54, bench-provisional, see above), but a release never restores a DEGRADED or HEAVY weapon by itself: that recovery is still the settle clock's one write, never a "released" flag |
| write | writes exactly `$TMP,,,,<value-base>,,,,,,,,*`: t4 only, absolute against the active weapon's compiled base. It never sends `$WEAP` or `$AMMO`, so recoil cannot reset or repair a magazine. The fake gun and F274 soak catalog implement the same contract |
| native owner | fn-23 smoke/EMP owns t4 for `SMOKE_MS` (6000 ms). The node cancels verification, sends nothing during that window, extends it on repeated Haze hits even when accuracy is already 0, and reasserts its latest target after native recovery. An accuracy-0 `$ALCD` arriving before its Haze `$HIR` opens a 400 ms pairing hold so frame order cannot cancel smoke |
| throttle | one writer, latest `value` wins; the minimum gap (`ACC_WRITE_MIN_GAP_MS`) throttles only a re-send. Existing reload, swap, overheat, reconcile, resync, stun, spawn-write, in-flight-shot and BLE-down guards remain conservative ordering barriers |
| verify | the next `$ALCD` naming the active slot (`_recoilObserve`, tok 2) is compared to the absolute target once the write's grace window closes; a mismatch retries ONCE; a second mismatch writes crisp t4, disables further writes for the rest of the life, and logs it |
| reset | `$SPAWN` clears t4, so spawn/revive reset the owner's offset knowledge and re-arm at CRISP with no old burst. A confirmed weapon swap re-arms to the new profile; moving to a flat/no-profile weapon writes t4 = 0 when needed because `$WEAP` did not clear the prior modifier |

**Seams for stance and flinch (also S42, not built here):** a future stance module can move the thresholds
`_recoilStep` reads from the motion sensor; a future flinch module reads `this._recoil.value` (today's live
accuracy) to decide how hard to jolt. Neither needs to touch the writer, the verify/retry loop, or `config.recoil`.

### 3.16 F68: a miss the node cannot see still wipes the headset's team colour

An accuracy-model miss (§3.15) sends **no `$HIR` and no `$HP`** (bench 2026-09-17) — the gun still plays its native
near-miss flash on the headset and the flash still goes dark afterwards (F68, bench 2026-09-09), and the node has no
frame to react to. The existing hit-driven repaint (`_onHp`, `dmg > 0`) cannot see this at all, so `tick()` now
repaints the team colour (or the active role's colour) on a plain interval, `TEAM_REPAINT_MS` (5 s), whenever the
player is alive and spawned — cheap on purpose: one `$HLED` write per interval, never a stream, and no different in
kind from the `hit`/`role` repaints already on this path.

---

### 3.17 Damage over time: the node holds the tick clock (S16)

The gun has no damage-over-time function we can rely on (`ir-effects-design.md` §6.3b: fn 24's delayed ticks were
measured only against a REPEATING source). The node builds it instead, because `$LIFE` takes negatives and a node
may write its own gun freely mid-match. Built 2026-09-19 in `engine.js` (`_poisonHit`, `_poisonTick`,
`_poisonStrike`), mirrored in `stage.py`; Tony's decisions of 2026-09-18/19 are the rules below.

| rule | what the node does |
|---|---|
| the table | MC ships `FrameBundle.dot` (contracts §3): `{"<ir_proto>": {weapon_id, per_tick, tick_ms, duration_ms}}` for every weapon in the GAME that declares `dot`, built off the match plan (`Compiler.dot_table`). The victim needs the shooter's numbers, not its own. A plan where another weapon shares a poison protocol does not compile. Today: the Toxin Rifle, protocol 11, 4 every 1000 ms for 5000 ms |
| recognise | EVERY `$HIR` whose token 2 is a key in the table starts the stack (there is no proc chance). `poisoned` plays once a pool frame says the player lives, or at the first tick for a hit that moved no pool: a lethal hit's scream owns the speaker (polish 2026-10-03); a refresh plays nothing. Only LIVE, spawned and alive |
| refresh, never stack | a later hit, from the same shooter or another, resets the stack to full duration and becomes the applier. Two shooters never run two clocks. The tick cadence is kept, so sustained fire cannot push the next tick out |
| tick | one `$LIFE` per interval on the OUTERMOST non-empty pool (shield, then armour, then health), mode 0 only (a mode 1/2 write revives a dead gun). A negative has no spill and floors at 0, so a tick that empties a pool loses its remainder. Each non-lethal tick plays `poison_tick` when the gun holds no clip and no announcer item waits or sounds. A tick due while the link is down or a reconcile or resync runs is skipped, and a stalled clock drops the ticks it missed, including a late tick once the stack has run out |
| not a hit | the `$HP` that answers a tick books no `hit_taken`, no pain line and no hit flash. The node matches the echo on what moved, not on timing alone: inside 1000 ms of the write, the tick's pool is the only pool that moved, by exactly `min(per_tick, what that pool held)`. A `$HIR` can land between a tick write and its `$HP` under sustained fire, so a newer `$HIR` does not disqualify an echo. An `$LCD` never takes the echo (review 2026-09-19) |
| end | expiry after the last tick, death, spawn, respawn (operator respawn too) and match end. A stack never survives a life |
| death | a lethal tick emits `$LCD` and no `$HP` (F64), and the `$LCD` path books it. A death inside 1500 ms of a HEALTH tick, with no newer `$HIR` latched, is the tick's (a shield or armour tick claims no death): the `death` fact names the MOST RECENT applier in `shooter_num`/`shooter_team` and carries `dot: true`, and the scorer credits that player like any kill (friendly rule included). No tick cue on a lethal tick: the death scream owns the speaker. The DOWN screen reads POISONED BY |
| restart | a stack restores its time left and its next tick (O9). An expired one restores nothing |
| show it | `state().poison = {leftMs, durMs, perTick, tickMs, ticks, by}`; the HUD draws a POISONED pill above the health with a countdown, a drain bar and the applier's name, dim red at night with no pulse |

Out of Mission Control coverage this behaves identically: everything after the first hit is local to one phone.
The cue ids are ear-confirmed on a real gun at $VOL 80 (Tony, 2026-10-02, F446): `poisoned` plays H12 ("Bubble
Acid", 1.9 s) on the onset only, never on a refresh. `poison_tick` drops its old voice line and is a POOL of two
"squishy bubbles" takes, H31 and H32 (0.6 s each), picked at random per tick on the queue slot (so a tick never
cuts another clip); no voice.

### 3.18 The smoke tell: why a player cannot hit anything (S53)

A fn-23 hit (the Haze, `<7,0>`) moves no pool and holds the victim's live accuracy at 0 for about 6 s, then the gun
gives it back in one step (bench 2026-09-18). Without a tell the player hears their own gun, sees nothing land, and
concludes the gun is broken. The node reads it from two frames it already parses: a `$HIR`, and an `$ALCD` whose
accuracy token DROPS to 0 within 400 ms of it, in either order. The EMP under `config.stun` is fn 23 too but has its
own STUNNED takeover, so it is not presented as smoke; it still owns t4 for the same native 6 s window. The tell ends when `SMOKE_MS` (6000) has run, when the gun reports
accuracy above 0, or on death, spawn, respawn and match end. `state().aim = {reason: 'smoke', acc, leftMs, totalMs}`
is the input to S55's ONE accuracy pill. Recoil now uses the same shape with reason `recoil`; the HUD puts RECOIL,
RELEASE TO STEADY and the recovery countdown where the reticle was. Smoke has display priority. Flinch and stance
remain unbuilt until their mechanics are specified. The writer/native arbitration is in §3.15. A smoke cue
(`_event('smoked')`) remains a hook with no presentation row.

### 3.19 Joining Mission Control: with no tap, or with one (contracts A60)

A phone joins with no tap when it can tell the MC is the one the player already trusted. It asks for one
tap when it cannot, and the JOIN row says why. The policy is `app/src/transport/autojoin.js`. The dial lifecycle
around it is `app/src/transport/mclink.js` (`McLink`), shared by the HUD and the station phone. Each node passes a
remember policy. `HUD_POLICY` remembers at dial only an address the player named (`remember` with `user`: a typed or scanned one), and any address that binds.
`window.brx.connectMc`, boot and reconnect store nothing at dial (so an address set over CDP is kept only once MC welcomes it). F659: every MC address goes through `normaliseMcUrl` (`app/src/mcurl.js`) first:
the console port 8765 and an `http(s)` console address map to the node port 8766, any path becomes `/ws`, and a `?s=` or `&pub=` query is
split into the join and never dialled. The stored address is the normalised one. The sweep never probes the console port. Cases:
`app/test/fixtures/mc-url-cases.json`.
`STATION_POLICY` remembers a trusted address at dial, and a discovered one only once it binds. A transport that binds
after a redial replaced it is stale: it is never remembered and it resets no auto-join state.

- **Two MCs on one LAN (F659).** The phone prefers the last-good MC (the address it last bound to, matched on host:port),
  else the newest `started_at` from the mDNS TXT record (`pickMc`, `app/test/fixtures/mc-pick-cases.json`). The sweep cannot
  read TXT: it takes the first hit and counts it as unknown (0), so a dated advert outranks it, and the welcome's `started_at`
  and `server_name` fill the HUD line `JOINED <server_name> (2 FOUND)` (shown only when more than one MC was in view).
  With a trust key the proof dial goes to the pick; without one the SEVERAL row offers the pick. The last-good MC is never
  pulled off by another one while its own dial is inside its welcome window; a short blip of the remembered MC can proof-dial
  another MC in view, once per 10 min, by design (the A60 rule).
- **A new phone is shown to the host (F659).** LAN trust is unchanged (a LAN hello is never refused for lacking the join
  secret). The first LAN hello of a player node id this MC home never heard from sets `State.notices.new_phone`, `NEW PHONE
  JOINED: <device>` (the node id when the hello names no device), for 10 minutes. The ids persist in `mc-seen-nodes.txt` (past 5000 ids new ones are still flagged, in memory). A hello over the backhaul is
  not recorded, so the phone is still announced on its first LAN hello. `--server-name` sets the name phones show.
- **No tap.** The remembered address (a QR, a typed address, a tapped JOIN, or an address that bound us)
  is redialled with the normal backoff for as long as the app runs. A missed first welcome clears
  nothing (F203 revised); a sweep starts beside the redial.
- **No tap, after a proof.** A discovery hit (mDNS or the sweep) at an address other than the remembered
  or dialling one is proof-dialled when the phone holds a trust key and the host is not cooling down.
  With several hosts, the proof decides which one is ours. The dial sends no `node_key`, no join secret
  and no utility proof, and the transport processes nothing from it until `welcome.mc_proof` matches a
  held key. A match joins as a trusted dial would, and the new address becomes the remembered one.
- **No tap, on first contact (F346 d, Tony 2026-09-25).** A never-joined phone (no trust key and no
  remembered address) that sees exactly ONE MC joins it with no tap. One MC is one distinct host:port
  among the hosts mDNS and the sweep reported, 3 s after the first of them (`FIRST_CONTACT_SETTLE_MS`), not
  one mDNS packet. The window starts at the first sighting and does not wait for a full sweep. The dial is untrusted: it sends no `node_key`, no join secret and no utility proof, but it
  sends `mc_enroll` and the nonce, so the MC that welcomes it issues the trust key and becomes the known MC.
  A first contact with no welcome cools that host for 10 minutes and shows the NEW row, or SEVERAL if
  discovery saw another host meanwhile. A first-contact dial never becomes RECONNECT MC's target until it
  binds, and a first-contact session never sends the utility proof.
- **The search goes on while unbound.** Out of a match, the player screen sweeps its own /24 again, 60 s after each pass,
  when it can read its own address. Each sweep round of a station phone first probes the address that the player screen
  last used (`brx.mc_url`); a hit there is untrusted, as any sweep hit is.
- **The utility proof is bound to its MC.** BACK TO HUD stores the MC url with `prior_utility`, and the
  HUD sends it only on a trusted hello to that url.
- **A second, different MC.** A phone that holds a key for any MC never first-contacts. Another MC gets the
  proof dial, fails it, and gets the NEW row; one tap joins it and enrols a second key. A phone with no key
  but a remembered address is not a first contact either: it keeps redialling that address and shows NEW.
- **Never overridden.** While a dial the player named is inside its welcome window, discovery changes
  nothing. A proof dial never becomes RECONNECT MC's target.
- **One tap.** Each case puts its reason in the JOIN row (it names its own tap):
  - no trust key, one other host, and not a first contact (a remembered address, or the host is cooling
    down): `NEW MISSION CONTROL · <ip> · TAP TO JOIN`;
  - no trust key, two or more distinct hosts (or all of them cooling down): `SEVERAL MISSION CONTROLS · TAP YOURS`;
  - a wrong proof, or none (an older MC): the same NEW row. A new host is expected, so the row is no alarm (Tony, 2026-12-30); the ⓘ log says that the proof failed.
  The start screen shows the row in place of MC NOT JOINED.
  The row lasts only while its host answers (`app/src/transport/offer.js`): two missed probes, 15 s apart, or a change of
  network remove it. A tap on a row with no answer for 45 s removes it and dials nothing.
  A failed proof dial cools that host for 10 minutes. A host that never answered gets no row at once.
- **The trust key.** A phone dial asks for its key (`hello.mc_enroll`). MC issues it once per node_id
  per install. The enrolling hello carries a random nonce, one per MC host, that the phone keeps until that host's key arrives; if
  the welcome carrying the key is lost, a hello with the same nonce gets it again within 60 s (F346). A phone that lost its key still redials its remembered address with no tap, but an MC
  that moved needs one tap. The phone keeps up to four keys, one per MC install it joined. A new key is
  always kept; it evicts the oldest key that never proved an MC, else the one proven least recently. A utility phone joins untrusted by design and holds no key.
- **After a demo restart.** `--demo` and `--ephemeral` make a new install secret on every launch, so the
  phone shows the NEW row and needs one tap.
- **What the proof does not stop.** MC answers a challenge for any node_id without authentication, so a
  host that can reach the real MC can relay a phone's challenge through it and pass. A pass makes that
  host the trusted MC: it receives the node_key, the join secret and the utility proof on the next hello,
  and can push config, starts and controls, and repoint the tunnel. The enrolling welcome also carries
  the trust key in clear over ws://, so one passive capture of it lets the capturer impersonate MC to
  that phone for as long as the key is held. The proof is not bound to host:port, because behind a
  portproxy MC's local address is not the address the phone dialled.
- **What first contact does not stop (accepted, F346 d).** A rogue host that is the only MC a fresh phone
  can see claims that phone: it gets the phone's enrolment and a trusted session, and the real MC is then
  an unproven host to that phone. The sweep stops at its first answer, so with mDNS filtered it cannot
  see a second MC. A reinstall or cleared app data makes the phone fresh again, so it can then auto-join
  a rogue host that is the only MC it sees. Tony accepts this trade-off: more than one MC on a field is
  unlikely.

## 4. The HUD — requirements and state mapping

The HUD is the player's whole world during a match. Design target: **readable at a glance, at arm's
length on a mounted phone, in direct outdoor sun, while moving** — and **fully dark at night**. It is a pure
render of engine state; it holds no game logic. **The pixels are `design/phone-hud.md`** (landscape, 844×390,
rail-mounted) and the shipping `app/src/hud/`; this section is the requirements the pixels must honour.

**The presentation gate (architecture review #5).** The engine decides whether a visual item may draw; the HUD
does not. `PRESENT` in `app/src/engine.js` gives each visual channel its rule: `hero`, `objective`, `feed`,
`card`, `callout`, `hillCallout` and `hint` draw only while live and alive, and `puLost` (ITEM LOST) only while
down. `Engine.show(channel, item)` is the only write path for a channel, and it drops an `alive` item that arrives
while the player is down. `state().presented` (`lanes`, `card`, `callout`, `hillCallout`, `hint`, `puLost`) is
what the HUD draws: `hud.js` and `hud/deathscreen.js` read it. The voice is outside the gate (`docs/announcer.md`
"My death wins", rules 3 and 8).

- **Glare:** maximum contrast, minimum chrome; colour = state, not decoration (green alive, red down/danger,
  amber warning, team colour only on identity); big tabular numerals; no thin strokes, gradients or shadows
  as the only signal; full brightness while foregrounded.
- **Blackout (night):** truly dark, not "dark theme" — pure `#000`, dim red readouts, no bright flash on
  damage/death (haptics carry it), minimum brightness, auto-on from `config.night` + a manual toggle. A
  display concern only; engine, frames and events are identical.
- **Honesty rule (README §2, contracts §4):** kills, assists, accuracy render as **"—"** until MC pushes them
  (a phone cannot observe them); deaths, ammo, pools and who killed you are locally real. Never show a
  fabricated kill count. ACCURACY shows only once MC has counted ≥ 1 hit and ≥ 10 shots. MC-owned numbers
  reconcile at coverage zones, not continuously; the header shows a "last synced" age.
- Player number shows as **`#<player_num>`** (1–63, exactly the wire value).

### 4.4 State → display mapping (single source of truth)

| lifecycle (§3.8) | STATE band | health/armor/ammo | stat row | notes |
|---|---|---|---|---|
| IDLE | "SET MY GUN" | — | hidden | scan picker (§7) front and center; no gun linked |
| CONNECTED | "waiting for Mission Control" | live from gun | hidden | gun linked, not yet kitted |
| KITTED | setting-up → BRIEFING → three slot plates PRIMARY / SECONDARY / PERK + READY UP | caps (loadout) | shown, all "—" | `kit_open` gates the plates (loadout.md §4.6); ready toggle sends `ready`; try-out panel lives here — **also where a finished match lands** ("MATCH OVER", then READY UP; A5.9) |
| LOBBY | "armed-pending" | caps from config | shown | head written, `ack_config` sent; awaiting `start` |
| ARMED (countdown) | **giant T-minus** | full caps | shown | M-START countdown; gun plays the cues |
| LIVE · ALIVE | the HUD | live | K/D/A/ACC | D is local-real; K/A/ACC = MC + last-synced age |
| LIVE · DOWN | **DOWN takeover** | health 0, ammo dim | frozen | countdown (auto) or the station lesson (scanner), the race to the cap while MC is linked |
| match over | **FINAL RESULTS**: "RESULT PENDING" beside the sync track until MC's `result` arrives, then the result screen | frozen | frozen | `OK` (`ackEnd`) leads to MATCH COMPLETE, then KITTED. "MC NOT REACHED · SEE MISSION CONTROL" after the 30 s settle window with no MC link (§3.13); never WIN or LOSE without a `result` |
| WS DISCONNECTED (LIVE) | amber MC dot only | last-known | last-known | non-destructive; expected for most of a park match. A tap on the MC label (or night mode) shows the detail pill |
| WS DISCONNECTED (before LIVE) | amber MC pill | last-known | last-known | MC is required before the match, so the pill stays |
| BLE DROPPED (any) | red "GUN LINK LOST" strip | frozen | frozen | the retry loop, unbounded while ARMED/LIVE |
| BLE RELINKED (LOBBY/ARMED) | amber "GUN RELINKED" while the head is re-written | frozen until the echo | frozen | §3.10 head re-write |
| BLE RELINKED (LIVE) | **RECONCILING takeover** "GUN RELINKED · SYNCING WITH YOUR GUN · weapon disarmed for a moment" | real pools kept | frozen | S7.1: never infers a death, never heals; 3 s disarmed, then re-armed at the real HP; no trigger pull asked |
| preflight fail (any) | small red chip, top strip | — | — | Wi-Fi/MC/battery/screen/gun/headset; tap → §5 |

### 4.5 Takeovers and moments (built 2026-09-03/04; the review log is `docs/hud-review-2026-09-03.md`)

Two kinds of overlay sit on the LIVE screen. **Takeovers** are persistent and own the screen while a state
holds (the chip bar hides under them); **moments** are transient: HIT and GAIN stack over RELOADING and SWITCHING,
and wait out DOWN and RECONCILING. The kill card is a lane, and a due one waits for any takeover to end.

| overlay | kind | trigger | copy / what it shows | ends |
|---|---|---|---|---|
| RELOADING | takeover | `$BUT,2,1` (reload handle) or ALT on a one-weapon gun (`easy_reload`) | weapon name, a progress track sized to the catalog `reload_s` × the equipped perk's `reload_mult` (MC applies the same to `$WEAP` t18) | the mag reaches its cap on the gun's slot, a shot fires on any slot, or the deadline passes after the last gain. Never while dead, in resync/reconcile, or with a dry reserve |
| SWITCHING | takeover | ALT with two weapons | STOWING → DRAWING tiles (art + names), a track that runs until the gun can fire the target (Tony 2026-11-09): the later of the swap plus the target's `$WEAP` t15 and the end of live fire plus the fired slot's t15 (§3.2a ALT; `ammo.js` `swapWindowMs`). A pickup's card runs for `FrameBundle.swap_ms`, the larger t15 of the two slots (Fast Hands halves it) | a shot on the new slot confirms the slot. A round on the old slot 250 ms or more after the press closes the card without a swap (GUN WAS ON). With neither by `swap_ms`, the node assumes the swap (READY), and the next shot's slot corrects it (§3.2a) |
| RECONCILING | takeover | a BLE rejoin while LIVE (S7.1) | GUN RELINKED · SYNCING WITH YOUR GUN · 3 s fill · WEAPON DISARMED FOR A MOMENT | `state().reconciling` clears |
| DOWN | takeover | death | auto mode: the countdown and GET TO SAFE SPACE FOR REDEPLOY (A49: larger and pulsing at warning level 2, a full-width 1 Hz band at level 3 after spawn kills); scanner mode: the **lesson** — HEAD TO YOUR TEAM'S RESPAWN STATION (then pull the trigger / and stand there, per `respawnGate`) → GET CLOSER + a closeness bar (RSSI vs the station's threshold) → HOLD… → PULL THE TRIGGER TO RESPAWN / RESPAWNING…; the death screen (§3.5): the killer and weapon, the callouts, and a game strip of the clock, the race to the cap, the hill and the player's kills and deaths, MC's numbers with an age tag once stale | revive |
| REDEPLOYED | moment | revive | the kit you go back in with (primary, secondary and perk, A14), a light sweep. A49: while a timed revive holds the trigger the line reads ACTIVATING WEAPON SYSTEMS… and turns to WEAPONS HOT when it goes live; a station revive reads SHIELD UP | at least 1.7 s, or the weapon delay + 0.4 s: 1.9 s at the 1.5 s default (A74, `lanes.js redeployOutMs`) |
| HIT / GAIN | moment | `$HP` down / up | the damage number + the shooter's team chip / +n POOL; one fade in, one fade out, never a repeating flash | 0.7 s / 1 s |

KILL and ALERT are drawn by the lanes (HERO, OBJECTIVE, FEED), not as moments; the centre priority and
the status rail are `docs/announcer.md` → *Layering and priority* (F368).

Rules that hold across all of them: one whiteout flash at most every 500 ms (WCAG 2.3.1) and none under
`prefers-reduced-motion`; nothing in the top-right 48 px gutter (the ⓘ diagnostics button lives there; native builds
also inset the whole frame 28 px under the status bar); the frame never shrinks below 844 CSS px (it is scaled, not
reflowed); the header shows two dots, GUN and MC, and mid-match MC out of range is the amber dot only (a tap on the
MC label shows the detail — playing out of range is the normal case); zero stats stay off the header; the result
tally is **this MC session's** games (the phone's all-time count lives in the diagnostics; MC-owned totals are F24).

---

## 5. Diagnostics + preflight — an optional info button for field debugging

Behind the `ⓘ` in the top strip (never in the player's way). A slide-over panel exposing the raw state, made
inspectable on the field:

- **Preflight (the top block; feeds `status.preflight`, contracts A4.9/A5.4):** expected SSID vs joined
  SSID (`ssid_ok`), MC reachable + last `welcome` age (`mc_reachable`), field SSID saved with auto-join
  (`auto_join_ok`), mobile data state where readable (`cellular_off`, a diagnostic only: the player is never told to change it), Do-Not-Disturb (`dnd_on`), clock-sync
  age and sample count (`synced`), phone battery % + charging (`phone_batt`), `screen_on` / `foreground`
  flags, gun link (`gun_linked`), headset (`headset_ok` = the link is up and the `$VERSION` probe read the headset joined; it is not the
  config echo, F550), firmware from the probe set (`fw`), outbox queue depth, `match_id`, `player_num`, `config_id`.
  Each row green/amber/red; the HUD chip is the rollup.
- **BLE link:** deviceId (opaque handle §8), connection state, retry count, last disconnect **HCI
  reason code** with plain-English gloss (`0x16` local, `0x13` gun/headset gate, `0x08` out-of-range,
  `0x3E` failed-establish — table from `docs/reference/ios-ble-notes.md` §2).
- **Last frames:** a live tail of parsed frames in/out, with the hardened reassembler's output.
- **Engine state dump:** hp/armor/shield/ammo/alive/shots, the `$HIR` latch, `deadAt`, team, caps, arm_state,
  go_live_t, resync/reconcile log lines, the station presence (`state().station`, utility.md §4.2).
- **Link + battery:** RSSI (from scan), `$VOLTS` pack%/cell mV, time since last `$VOLTS`.
- **Timings:** clock offset vs MC (contracts §7), last heartbeat sent, Transport state.
- A manual **reconnect**, the utility-role switch (7 taps; utility.md §1) and **SHARE LOG** (§6). There is no
  PANIC button on the phone (design-review 2026-08-26 round 6).

The panel is diagnostic-only — it must not be a path to arm/fire the gun in a way that bypasses the engine.

---

## 6. Log capture + export

- **Rolling ring buffer**, bounded (size + line count), timestamped, persisted across restarts. Captures:
  frames in/out, connect/disconnect + reason codes, state transitions, emitted Events, config/bundle applied,
  resync/reconcile actions, panic.
- **Offer to MC:** on connect (or when MC asks) the node sends `log_offer{node_id, bytes, lines}`; MC replies
  `pull_log{reason?}` (A25: gated on the node — never while ARMED/LIVE or with unacked facts; the one exception is F731, LIVE while the node reports `gun_locked`, §3.14); the node uploads the buffer as **`log_data{seq, chunk, last}`** messages, chunks **≤ 48 KB**
  (under the 64 KB envelope cap).
- **Share out:** a **Share** button in diagnostics uses the native share sheet to export the log as a text
  file — `brx-node-<gun_tail>-<ts>.log`.
- **Redaction:** the log is field-debug data, not PII — it contains the opaque deviceId, the gun's advert
  name and player numbers. Don't log vanity gamertags beyond what MC sent.

---

## 7. BLE plumbing to preserve (reference, don't re-derive)

All of this exists in `app/src/brxlink.js` / `app.js` and is **hardware-proven** (ADR-0001 confirmations; iOS
handoff; the two-node game 2026-08-25). **Carry it forward unchanged**; the notes say *why* so a refactor
doesn't regress it.

- **Init exactly once.** `ensureInit()` memoizes `BleClient.initialize({androidNeverForLocation:true})`.
  iOS `initialize()` **replaces** the CBCentralManager and drops every live gun. **A "rescan" button must not re-init.**
- **Connect-with-retry.** BRX establishment succeeds ~1 in 3; retry with a guard closure. `deviceId` is
  committed **only on a successful connect** so arming can't enable for an unconnected gun. **While ARMED or
  LIVE the reconnect loop is unbounded with backoff** (500 ms → 10 s cap, jitter). The interactive
  (IDLE→CONNECTED) behaviour stays 5–6 attempts where the user is the loop.
- **Continuous low-latency scan picker.** `requestLEScan({allowDuplicates:true, scanMode:2})` + our own
  in-app list, showing name + **tail** + **RSSI** (closest = in your hand). Enrolled guns advertise
  `<$NAME>-<tail>` → unambiguous. The same scan carries the utility beacons (utility.md §6).
- **Hardened reassembler.** `pump()` splits on both `*` and `$` boundaries to survive merged notifications
  (`$ALCD,..$BUT,0,1,*`). The fake gun must reproduce the full bench-captured frame traffic (other slots' clip
  caps included) or the HUD passes tests it fails on real guns.
- **20-byte chunking + pacing.** `sendFrame` writes 20-byte chunks with `writeWithoutResponse` + 8 ms
  inter-chunk / 18 ms inter-frame sleeps; a per-device write queue serializes writes.
- **`androidNeverForLocation`** in `initialize()` **and** the `neverForLocation` manifest flag (via
  `app/scripts/android-setup.sh`). iOS needs `NSBluetoothAlwaysUsageDescription` (via `ios-setup.sh`).
- **Auto-reconnect** on `onDrop` with the same retry loop, guarded by `me.deviceId` — followed by the **§3.10
  reconcile / head re-write**.
- **Before a bundle exists the node sends only the pre-config probe set** (§3.1) — nothing else, ever.
- **Network gates are contracts §5c**, not this module's: the node only *reports* their state in `preflight`.

---

## 8. Cross-platform notes

- **`deviceId` is opaque.** Android → MAC, iOS → per-device CoreBluetooth UUID. **Never persist it and expect
  meaning on another phone/OS** (contracts §1). Binding to MC uses the **gun tail/name**, not the deviceId.
- **Scan labels:** the tail suffix is real on Android; on iOS it is derived from the UUID and only locally stable.
- **Blackout works on both** — pure CSS/brightness. Keep-awake, brightness, haptics, foreground-service/
  background-mode (§3.11), advertising (utility.md §6) and share all go through Capacitor plugins.
- The **node** stays Capacitor (Android + iOS) — one web UI/engine, native BLE. Web Bluetooth is **ruled out**
  (ADR-0003).
- iOS deployment target 16.2 (`app/scripts/ios-setup.sh`); iPhone X (16.7) supported. Generated `ios/`/`android/` are rebuilt —
  platform settings live in `app/scripts/*-setup.sh`, never hand-edited in Xcode/Studio.

---

## 10. Open questions

**There is no §9, on purpose.** The old §9, "Task breakdown", was retired in the 2026-09-06 docs
consolidation (`323732d9`). The numbering stays as it is because `contracts.md` and `weapon-design.md` both
cite this section as `node.md §10-Q12`.

These questions carry no ids. Anything that needs tracking gets a row in [`../FOLLOWUPS.md`](../FOLLOWUPS.md),
which is where open work lives; closed questions are in git history.

- **Q2: a station beacon as a presence source (`$HIR` tok2 = 15).** Post-MVP: FOLLOWUPS/post-mvp **F338**.
- **Q4: the `$VOLTS` token map** (tok 3 vs tok 4 for pack %). Q20 in `post-mvp.md`.
- **Q5: cached-context rejoin (§3.7).** How much of a prior game may a power-cycled phone re-arm from cache without MC in range? `CONFIG_TTL_MS` plus a stale-config warning. Q22 in `post-mvp.md`.
- **Q6: keep-awake vs. battery.** Measure the drain over a long event. Q23 in `post-mvp.md`.
- **Q7: a side-effect-free gun state probe** (the only way to catch a gap-death, §3.10). Q24 in `post-mvp.md`.
- **Q10: iOS queued BLE notifications on resume.** Q21 in `post-mvp.md`.
- **Q12: should `hit_taken` carry the shield delta as its own field?** `dmg` already counts it (§3.2). FOLLOWUPS/post-mvp **Q12′**.
