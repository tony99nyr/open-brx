# Running a match
Last verified: 2026-12-20

How to get from a bag of taggers to a finished game with a scoreboard. There are two ways to run
one, and the simpler way needs nothing but a laptop.

## The two ways to run a game

**A laptop on its own.** Your laptop holds a Bluetooth link to every tagger and runs the whole game.
Everyone has to stay within Bluetooth range of it, which is a room or a small yard. This is the
simplest thing that works and it is proven on hardware: on 2026-08-25 one command ran a full scored
Team Deathmatch on two real taggers, with spawn, hits, deaths, host-driven respawn, a frag limit and
the correct winner. A three-tagger synced start is proven too. The command is:

```
python -m brx_mcp play tdm <addr1> <addr2>
```

Get the addresses from `python -m brx_mcp scan`. Add `outdoor=1 volume=90` outdoors: the default
volume of 80 is set for indoors.

**Mission Control plus a phone on every tagger.** Each player carries a phone running the BRX
Companion, which holds the Bluetooth link to that player's tagger and runs that player's game. Mission
Control on a laptop writes the game, starts it and adds up the results over the field Wi-Fi. This
is what scales to a real field, because the Bluetooth link rides the player instead of sitting on
the laptop. It has run whole matches: a 300 second free-for-all on 2026-08-30 with two iPhones and
a MacBook host, and an outdoor Team Deathmatch on 2026-09-01 with two Android phones. On 2026-10-17 a
field session played four matches (Free-for-all, Team Deathmatch and two King of the Hill) with four
player phones and two station phones. It is also unfinished and changes week to week, and the
published Android build can be behind the current game rules. Three things have never been run: a
dispersed start with players out of Wi-Fi range before T-0, a recovery after real coverage loss, and
a 20 minute soak. The 2026-10-17 field day does not count as that recovery, because all four player phones stayed on the Wi-Fi and kept sending status all day. It did lead to fixes in how Mission Control waits for results, which were then measured and tested. On 2026-12-06 a field session played eight 5-minute matches with four player phones. Phones dropped off the Wi-Fi mid-match, and between matches Android kept them off it. That led to the OFF THE FIELD WI-FI line and CONNECT AND SYNC (see *When something goes wrong*).

## What you need

For the laptop-only way:

- A laptop with a Bluetooth radio (Windows or macOS; Linux through BlueZ is untested).
- The software: clone the repository and run `./start.sh --setup-only` (`start.cmd` on Windows). See
  [Install](/docs/install/).
- Your taggers, each with a charged headset **switched on**.

For Mission Control plus phones, all of the above, and:

- A Wi-Fi router for the field. It needs no internet. A battery travel router is the recommended
  option and is what the first two live matches used. The laptop's own hotspot works for a small game.
- One phone per player, with the Open BRX app installed and paired to that player's tagger
  **before** match day. Install it at home, where there is internet.
- The armory map for your taggers (`~/.brx-mcp/armory.json`) on the machine that will host.
- Keep `~/.brx-mcp/mc-install-secret` on the machine that hosts. A new one makes every phone scan the QR again.
- Put the router in the middle of the field, raised. Give it a steady internet uplink or none at all.
- Type the field Wi-Fi password once in Mission Control (menu, Field Wi-Fi), so CONNECT AND SYNC can try to rejoin it after the match.
- Optional, for phones that have a data plan: internet at the laptop and `cloudflared` installed (the
  start script offers to install it for you and keeps it at version 2026.10.2 or later). See *Reaching phones over the internet* below.

Every `python -m brx_mcp` command on this page runs through the virtual environment the install step
created: `.venv/bin/python` on macOS and Linux, `.venv\Scripts\python.exe` on Windows, or activate the
venv first and drop the `.venv/bin/` part.

## Before the players arrive

**Once per tagger (the armory).** Do this at home, once, and again only if you re-pair a headset or
rename a tagger. Stock taggers are identical and unlabelled, so this is what makes each one
self-identifying.

1. Power on **exactly one** tagger and switch every other one off. With a single tagger visible on
   Bluetooth, the advert you see is certainly the tagger in your hand.
2. Cable it to the machine over USB (the "Programing Port") and run
   `python -m brx_mcp enroll <GunName>`. That reads the device record, saves a backup, binds the
   serial number to the Bluetooth address and writes the tagger's name.
3. Name the tagger its **headset sticker code**, not a player's nickname. The tagger then announces itself
   on every scan, and nicknames stay a display layer in Mission Control.
4. Print that same code on a label and stick it on the tagger, so anyone can grab a tagger and its
   correct headset without guessing.
5. Power-cycle the tagger and run `python -m brx_mcp armory` to confirm the row.

`~/.brx-mcp/armory.json` holds headset PINs. Keep it out of any repository, and copy it to the
match-day machine: a fresh laptop has an empty one and will show no taggers.

**Every match.** Charge everything. Use taggers that have been powered off since the last session,
because a tagger left powered all day starts refusing links. Put the router up, join the laptop to
it, and start Mission Control:

```
./start.sh
```

(`start.cmd` on Windows.) Every launch saves its own log under
`~/.brx-mcp/sessions/<launch-id>/mc.log`, so there is nothing to redirect by hand.

Open the exact link it prints, including the `#tok=` part. That is the operator token, and it is
new every launch. On each phone: join the game Wi-Fi and turn Do Not Disturb on. Leave every
other connection setting alone: players never change mobile data or Wi-Fi options.

## Muster

This is the per-game arming, and it is where a bad start gets caught.

1. **Eyeball every headset first.** A headset slow-blinks rainbow when it is disconnected or
   unpaired, and a tagger with a dark or unpaired headset **silently refuses to join**, with no error
   and no voice line. This is the single most common cause of "only two of the three taggers started".
   A settled headset shows its team colour before the game and goes dark once play begins, which is
   normal.
2. **Get each player onto a tagger.** Add the player in Mission Control. Assign the player's tagger in
   KIT, in the gun list on the player's row. Mission Control then waits for that tagger. On the phone,
   the player taps **SET MY GUN** and then taps their own tagger in the list under SCANNING FOR
   TAGGERS. The phone connects to that tagger and reports it to Mission Control. To swap to another tagger before the match, use **CHANGE TAGGER** on the
   phone's diagnostics panel.
3. **Kit them out.** Set display name, team, weapon and voice. A weapon change can push a silent
   try-out so the player fires and reloads to feel it. A configured but unspawned tagger ignores
   incoming shots, so try-outs are safe in a crowd. Point the tagger away from people anyway.
4. **Ready up and push.** Players ready up on their phones, then you push the configuration to every
   tagger. Each tagger answers with an echo. A tagger that does not echo is almost always a headset problem,
   and it blocks the start. Add every player **before** the push: a player added afterwards is not
   sent a game and needs a re-push.
5. **Check the board has no reds.** Amber never blocks a start. Reds do, and each one names its own
   fix.
6. **Start with a runway.** The default is 30 seconds; pick a longer one for walk-to-your-base time. Every phone
   counts its own tagger down and spawns it at zero, so no signal is needed at the moment of start.
   Confirm every player shows armed and counting. If you need to abort, do it **before** players
   scatter: a phone already out of range never hears the cancel.

On the laptop-only way, muster is the same eyeball check plus the one `play` command, which
configures every tagger first and then spawns them together.

## Reaching phones over the internet

By default the field is an island: phones reach Mission Control over the field Wi-Fi and nothing else. If the
laptop has internet (a travel router with a SIM, or tethered to a phone), you can also let any player phone
that has a data plan reach Mission Control from wherever it has signal. Nothing is installed or configured on
the phones. This is optional, and a match never depends on it.

1. Install `cloudflared` on the laptop once (`brew install cloudflared` on a Mac). No account, no login.
2. Start Mission Control as usual. Mission Control turns the tunnel on by itself when you push the game to the
   phones in kit. It also turns it on the first time a phone reports mobile data. Arming never waits for it. To start it
   sooner, go to the **Armory** screen, find **REACH** in the join panel and press **TURN ON** under INTERNET. The row reads STARTING, then UP with a hostname. If it reads ERROR, the text
   beside it is the reason; the usual one is no internet at the laptop. When every phone on the board is
   green, the Armory also shows **ENABLE BACKHAUL** beside **HARDWARE READY**. It does the same thing as
   TURN ON, and you can go on to PLAY while the link starts.
3. The join QR now carries both addresses. New phones scan it as always. Phones that already joined over
   Wi-Fi pick the internet address up by themselves; nobody rescans.
4. In the **Lobby**, each row shows LAN or BACKHAUL, and the header says how many phones are on backhaul.
   Phones stay on the field Wi-Fi while it works. A phone uses the internet address only after it loses the
   Wi-Fi, so every row reads LAN until then. A phone on backhaul keeps getting kill confirms, score and the
   result anywhere it has signal. The chip
   also says how many of those are on mobile data. A phone on mobile data counts as covered
   when it is on backhaul, or on the Wi-Fi while the backhaul is up (it can switch to it). When every phone is covered,
   the score cap reaches every phone that keeps its signal.

What it needs and what it does not do: the laptop must have internet; the phone must have a data plan and a
signal, so a park with no cell service plays exactly as it does without it; the time limit is still required.
If the tunnel dies, a banner says so on every screen and the phones fall back to Wi-Fi on their own. Turning
it back on gives a new hostname, which only matters for a phone that never comes back into Wi-Fi range: that
one rescans the QR. You can also start with the tunnel on: `./start.sh -- --tunnel` (anything after
`--` goes to Mission Control). To keep it manual, start with `./start.sh -- --no-tunnel`. If you turn it off
on the console, it stays off until Mission Control restarts or a new session starts.

Two rules from the first field run: **do not turn the tunnel off during a session** (every phone on it drops and
must rescan), and **wait for the row to read UP before anyone scans**. A new hostname can take a few minutes to
reach some home routers; a phone that asks too early may need to wait that long before its scan works.

## During the match

Mission Control is setup, start and recap only. It is **not** Bluetooth-connected to any tagger while
you play. Each phone runs its own tagger's game loop and reports over the Wi-Fi when it can.

You can watch the live board, end the match early, recall a running game, and (with an explicit
confirmation) panic-stop the reachable taggers. A panic leaves a tagger unable to register hits until it
is re-armed or power-cycled, so it is a stop, not a pause. You cannot change loadouts, add players
or re-push a game once it is live.

A player who walks out of Wi-Fi range is **stale, not gone**. Their row shows the last known values
and how old they are, their events queue on their own phone, and everything flushes and is credited
exactly once when they walk back into coverage. So a scoreboard can be behind while the final result
is still correct. Tell players not to press the power button and not to take calls: a locked or
backgrounded phone pauses the HUD's timers until it is back in front.

## After

At the time limit, or when you end the match, Mission Control works out per-player kills, deaths,
accuracy and medals. It names the winner only after every player phone and every control point has
sent its last results, or until the operator taps FINALISE, or until 2 minutes pass after the whistle. A kill lives in the victim's report, so a phone that is still out of range
can change the winner.

While Mission Control waits, the recap shows the wait:

- The header reads MATCH OVER · WAITING FOR RESULTS. The panel reads **RESULTS PENDING**, with no
  winner and no team score.
- WAITING FOR names the phones and hills that are still missing, for example WAITING FOR ECHO,
  CONTROL POINT 1. A long list becomes a count, for example WAITING FOR 5 PHONES · 1 HILL.
- FINAL IN m:ss counts down to the automatic release, 2 minutes after the whistle.
- **FINALISE** releases the result at once. It takes two taps. After the first tap the button reads
  TAP AGAIN: FINAL WITHOUT 2 PHONES (or whatever is missing). The second tap confirms.

After the release the panel names the winner. A line under it names what the result left out: FINAL
WITHOUT after FINALISE, or FINAL AFTER 2 MIN WITHOUT after the automatic release. A phone that syncs
later still merges in. If it changes the result, the recap shows RESULT CHANGED.

On the player's phone the results screen reads RESULT PENDING until the result arrives. It reads MC NOT
REACHED · SEE MISSION CONTROL only when two things are true: the phone has not reached Mission Control since the whistle,
and 30 seconds have passed. Walk that phone back into Wi-Fi range. A phone that reached Mission Control
after the whistle and then dropped stays on RESULT PENDING. A phone that still holds unsent results gets no result until it has sent them. A result
released without every phone shows PROVISIONAL · SCORES STILL ARRIVING. If a late phone then changes
the winner or the outcome, the phone shows RESULT UPDATED.

The kill medals (First Blood, Double Kill up to Killionaire, Killing Spree, Unstoppable) are named after the
voice lines built into the Battle Company tagger's own sound bank, except Beat Down (Halo's name, over the gun's
"Fatality" line) and Killjoy (text only, no line). Open BRX ships no audio. If a rights holder objects to a name,
we will rename it.

After a match, each phone sends its log and its recent raw Bluetooth frames to Mission Control by
itself, when it is back in range and no game is running. This needs **Log sync** on the **Armory** screen
set to **AUTO**, the default. The HUD keeps the log and the frames in memory only, so closing
the app first loses anything not yet sent. If a phone cannot reach Mission Control, have the player
press **SHARE LOG** on the HUD's diagnostics panel before closing the app. The launch folder
`~/.brx-mcp/sessions/<launch-id>/` already holds the session database (`session.sqlite`) and the
Mission Control log (`mc.log`); copy it off if you want to keep it. Results export as CSV,
and every finished match of the session stays available. Starting the next game is one action, and
you can keep or clear the roster. Power the taggers off between sessions.

## Reporting a problem

Found a bug? Make a report and file it on GitHub:

```
./start.sh --report
```

(`start.cmd --report` on Windows, or press **Report a problem** in the console.)

The command finds your newest Mission Control session and writes a zip file,
`open-brx-report-<launch-id>.zip`, in that session's folder under `~/.brx-mcp/sessions/`. It prints
the full path. It replaces player names, tagger ids, PINs, IP addresses, your
home folder and tokens first. It does not change names shorter than 3 letters, bare numbers, or
text you typed (team and game names). So **open the zip and check it before you post**: the issue
you file is public.
It then opens a prefilled GitHub issue in your browser and shows the zip in your file manager.
Drag the zip into the issue form, describe what happened, and submit it.

## When something goes wrong

**Only some of the taggers joined.** A headset that is off, unpaired or flat makes its tagger refuse to
join, silently. Look for the rainbow blink, fix the headset, power-cycle that tagger and push again.

**A phone shows as on the wrong Wi-Fi, or Mission Control unreachable.** The field router has no
internet, so Android decides the network is dead and sends new connections over mobile data, where the
game network cannot be reached. After a range drop mid-match, Android also blocks the router for a while
(5 minutes, then 10, then 20). The app's held Wi-Fi request does not stop Android from dropping the game
Wi-Fi or from blocking it. Mission Control shows an amber OFF THE FIELD WI-FI line when a phone is on another
network. After the match, the player taps CONNECT AND SYNC on the phone's result screen. It tries to rejoin the
field Wi-Fi (Android may ask the player to approve the network, and opens its Wi-Fi panel if the join fails),
finds Mission Control and sends the results. It needs the field Wi-Fi password, which the host
types once in Mission Control (menu, Field Wi-Fi). CONNECT AND SYNC is not yet bench-proven. If it fails,
tap the field network in the phone's Wi-Fi settings, which clears Android's block. Mission Control turns the internet tunnel
on by itself when it hears that (see *Reaching phones over the internet*). If an operator turned it off, turn
it back on. That phone then reaches Mission Control over mobile
data by itself, and its row reads BACKHAUL. A phone with no mobile data at all has no internet route to lose, but it can
still drop off the game Wi-Fi: use the steps above.

**A tagger will not connect, or connects and drops straight away.** A tagger left powered all day
starts doing this: power-rest the taggers between sessions. Establishing a Bluetooth link succeeds
roughly one attempt in three anyway, and the automatic retry is the fix, so give it a moment. If a
tagger never appears at all, a forgotten `brx_mcp` process from an earlier session may still be holding
it: a held tagger stops advertising and looks broken. Kill the old process and it comes straight back.

**A tagger is called Tactix2 again.** Someone opened the Callsign app on it, which wipes the name you
enrolled. Re-stamp it with `python -m brx_mcp rename <address> <name>`, and do not open Callsign on
an enrolled tagger.

**The console says the operator token is required, or shows Mission Control offline while the server
is plainly running.** That is nearly always a stale token: a bookmark without the `#tok=` part, or a
restart, which mints a new one. Open the link the server printed this time.
