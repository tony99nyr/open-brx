# Host a game day
Last verified: 2026-12-30

You have some BRX taggers and some friends, and you want to run a game. This page takes you from the box to
the final score, with Mission Control on a laptop and a phone on every tagger. You need no experience.

```data
explain-setup
```

## What to bring

- A **laptop** with Open BRX on it. [Install](/docs/install/) shows you how. Bring its charger.
- Your **taggers and their headsets**, all charged.
- One **phone** for each player, with the [Open BRX app](/download/) and a mount. Install the app at home,
  where you have internet. The iPhone app is a TestFlight beta.
- A **Wi-Fi router**. A small battery travel router is a good choice. The laptop's own hotspot works for a small game.
- If you like, a spare phone as a [hill, a respawn station or a powerup](/docs/stations/).

Do you want to practise first? Run `./start.sh --demo` on the laptop. It plays a whole match with pretend players, and
you need no taggers.

## Set up your taggers, once

Out of the box, every tagger looks the same, and on your phone the names look alike. So give each one its own code. Each
headset already has a code on a sticker. You use that code everywhere: on the tagger, in the app and in
Mission Control. Do this once at home. You need a laptop with Bluetooth and a micro-USB data cable.

![The same code, GUN-A, on the headset sticker, on the tagger label, on the phone and in Mission Control](/photos/host-codes.svg)

The pictures on this page use a made-up code, GUN-A. Use the code that is on your own headset.

1. Get the laptop ready. In the folder that holds `start.sh`, run `./start.sh --setup-only` (on Windows,
   `.\start.cmd --setup-only`).
2. Switch **one** tagger on, with its headset. Switch all the others off. With one tagger on, the laptop cannot
   name the wrong one.
3. Connect that tagger to the laptop with the micro-USB cable. Use the "Programing Port", not the charging port.
4. Give the tagger its code. On a Mac:

   ```
   .venv/bin/python -m brx_mcp enroll GUN-A
   ```

   On Windows:

   ```
   .venv\Scripts\python.exe -m brx_mcp enroll GUN-A
   ```

5. Wait for the line that starts with `ENROLLED`. The command also prints the code that the headset sticker
   should show. If your sticker shows a different code, you have the wrong headset for this tagger. Find the headset
   with the printed code, and run the command again with that code before you make the label.
6. Write the same code on a label, and **stick the label on the tagger**.
7. Switch the tagger off and on. It now uses its new name.

Do the same for each tagger. Do it again only if you pair a tagger with another headset or change its name. To see the full list, run the command again with `armory` in place of
`enroll GUN-A`.

**What you see after it.** In Mission Control, the **ARMORY** screen lists each tagger by its code. A tagger
with no phone yet is under **KNOWN GUNS · NOT SEEN**. When a player's phone connects to it, it gets a card with its
battery, its headset and the player's name.

![A tagger card in the Armory: the code GUN-A, the player, the battery and the headset](/shots/mc-gun.jpg)

- Do not open the Callsign app on these taggers. It wipes the name. [Here is the fix](/docs/run-a-game/#when-something-goes-wrong).
- The codes live in the file `~/.brx-mcp/armory.json` on that laptop. The file also holds your
  headset PINs, so do not share it. If you host from another laptop, [copy three files to it](/docs/run-a-game/#before-each-match-day).
- You can play without this step. Mission Control then marks the tagger **UNREGISTERED**, and you have to
  work out which one is which.

## Set up the Wi-Fi

The phones and the laptop talk over your router. It needs **no internet**.

![The router stands in the middle of the field, up high. The laptop and all the phones join the same Wi-Fi](/photos/host-wifi.svg)

1. Put the router in the **middle of the field, up high**. Give it steady internet or none at all. Internet that
   comes and goes is worse than none.
2. Join the laptop to the router's Wi-Fi.
3. Start Mission Control: run `./start.sh`, or double-click `start.cmd` on Windows. It opens in your browser.
4. **Save the Field Wi-Fi before any phone joins.** In Mission Control, open the **☰** menu and choose
   **Field Wi-Fi**. If it shows another network, press **CLEAR** first. Type the router's name and password, and press
   **SAVE**. It must read **SAVED**. A new name always needs its password typed again. For a network with no
   password, tick **NO PASSWORD** if the window shows it. If it does not, leave the password empty. If the name is
   the same, press **CLEAR** first.
   Mission Control gives this password to the players' phones. So use a network that is only for games, and do not save the
   password of your home Wi-Fi. If you skip this step, press **CLEAR** there: a password from an earlier
   day is still saved. A player then joins the Wi-Fi by hand after the match.
5. **Put the join sheet on the table.** After **SAVE**, press **PRINT JOIN SHEET** in the same window, then **PRINT**.
   Join each phone to the same Wi-Fi: each player scans the sheet.

Tell the players: **scan code 1 if you need the app, scan code 2 to join the Wi-Fi, then open the app.** Nobody types
the password. A phone can ask whether to stay on a network with no internet: the answer is **yes**. If a camera does
not offer to join, join by hand. Each player also turns on Do Not Disturb. Players never need to change a mobile data
setting.

The sheet stays good until the Wi-Fi name or password changes, so you can laminate it. The app comes first on it,
because the download needs the internet and your router can have none. The sheet has no written password and no
Mission Control join code. Anyone who can scan the Wi-Fi code can join your network. With no printer, open
**ARMORY** and press **SHOW WI-FI CODE** under **JOIN THE WI-FI**.

![The Field Wi-Fi window in Mission Control, with a name, a hidden password and the line SAVED, PASSWORD SET](/shots/mc-field-wifi.jpg)

**Why you save the password.** Phones lose the Wi-Fi when players run far away, and Android does not always go
back to it. After the match, the phone shows a **CONNECT AND SYNC** button. One tap asks the phone to join
your Wi-Fi again, finds Mission Control and sends the score. The phone gets the password at the moment it joins
Mission Control. If you save the password later, a phone gets it the next time it joins.

![The phone after a match, with the CONNECT AND SYNC button](/shots/hud-sync.jpg)

CONNECT AND SYNC is new, and it is **not yet proven on real phones**. If it cannot join by itself, Android opens
its own Wi-Fi panel. Tap your field Wi-Fi there.

**Do the phones not find the laptop?** Some home routers keep their Wi-Fi bands apart. A laptop on 6 GHz then
cannot reach a phone on 5 GHz. **Move the laptop, never the phones.**

- On a newer MacBook, open System Settings, then Wi-Fi, then *Details* beside the network. Set *Wi-Fi 6E Mode* to
  *Off*.
- On any other laptop, join the router's 5 GHz or 2.4 GHz network.
- Do not use a guest network. It blocks this traffic too.

## The internet backup (backhaul)

This part is optional. You can skip it, and a field with no internet is fine.

**What it is.** A second way for a phone to reach your laptop: over mobile data, when it is too far from the
Wi-Fi. Mission Control calls it the backhaul. The phone uses it only when it loses the Wi-Fi.

**When it helps.** On a big field. A player who is out of Wi-Fi range still gets kill confirms, the score and
the result.

**What it needs.** Internet at the laptop, a free tool called `cloudflared`, and a phone with a data plan and a
signal. The start script [offers to install the tool](/docs/install/#reaching-phones-over-the-internet). You
need no account.

**How it starts.** Open **ARMORY**, find **REACH** and press **TURN ON**. Do that while the phones are still on your
Wi-Fi: a phone that is already out of range cannot get the new address. If you forget, Mission Control starts it when you
push a game to the phones.

**How you know that it is on.** Look at **REACH** in the **ARMORY**. The **INTERNET** row reads **UP** and an
address. If the row reads ERROR, the text beside it gives the reason. The usual reason is no internet at the laptop. The
match works without it.

**What the players see.** Nothing to set up. A phone that already joined gets the address by itself. In the **LOBBY**,
each player has a small tag: **LAN** means the Wi-Fi, and **INTERNET** means the backup. Everyone reads LAN
until a phone loses the Wi-Fi.

Two rules:

- **If the row reads STARTING, wait for UP before a new phone scans the code.** A new address can take a few minutes to
  work. If the row reads OFF, scan now: the code works on your Wi-Fi.
- **Do not turn it off during the day.** Each phone that uses it drops out and must scan the code again. The backup also
  stays off until you turn it on, start Mission Control again or start a new session.

A phone that Mission Control cannot hear does not know that a score limit was reached. It plays to the time limit. So
always set a time limit. [Running a match](/docs/run-a-game/#the-internet-backup-in-detail) has the finer rules.

To stop it from starting by itself, use `./start.sh -- --no-tunnel`. **TURN ON** still works. To start with it on, use
`./start.sh -- --tunnel`.

## Run a game, start to finish

```data
explain-host
```

Work through the tabs at the top of Mission Control, from left to right: **ARMORY**, **PLAY**, **KIT**, **LOBBY**,
**MATCH**.

### 1. Get everyone connected

1. Switch on each tagger, then its headset. **Look at every headset.** A slow rainbow blink means that it is not
   connected. This is the single most common cause of a tagger that does not join.
2. Each player opens the app. Phones on your Wi-Fi find Mission Control by themselves, and the app then
   reads **MC JOINED**. If it still reads **MC NOT JOINED** after some seconds, open **ARMORY** on the laptop and press **SHOW QR CODES**. The player
   taps **ⓘ** at the top right of the app, then **SCAN QR**, and scans the join code.
3. The player taps **SET MY GUN** and then taps their own tagger in the list. The code on the label tells them
   which one. The list shows four more characters after the code. If the app already shows the right
   tagger, skip this step, but tap **ⓘ** and check that Mission Control reads **LINKED**. For a wrong one, tap **ⓘ** and **CHANGE TAGGER** now: when the phone has a name in Mission
   Control, the button is locked.
4. In the **ARMORY**, give a name to each new phone. You can also add players in **KIT** and give each one a tagger there.

![The phone lists the taggers near it, with GUN-A at the top](/shots/hud-scan.jpg)

### 2. Pick the game

In **PLAY**, pick a mode. Team Deathmatch is a good first one. Set the time and the teams, then press **LOAD**.
Then press **CONTINUE TO KIT**. Use that button, not the tab: it also opens the next screen on the players' phones.
[Modes and game setup](/docs/modes/) explains each choice.

![The PLAY screen: the game mode, the time, the countdown and the teams](/shots/mc-guide-play.jpg)

### 3. Choose teams and weapons

In **KIT**, check each player's team, tagger and weapons. Players can also pick their own weapons on their phones, if you
allow it. A player can fire a new weapon to try it, and the shots do not count. Point the tagger away from
people all the same.

### 4. Ready, push, start

1. Each player reads the game on their phone, taps **BUILD MY KIT** or **SEE MY KIT**, and then taps **READY UP**. The **LOBBY** shows you who is not ready.
2. Press **PUSH CONFIG**. This sends the game to every tagger. Add every player before you push. If someone comes
   late, push again.
3. Check for red. A red line stops the start and tells you the fix. If a tagger does not answer, look at its headset first. If **ARM COUNTDOWN** stays grey, read the
   **GUNS READY** list below it. If the list names no tagger, read the line beside the button. One of them says what
   Mission Control waits for.
4. Press **ARM COUNTDOWN**. The countdown is 30 seconds. Pick a longer one if people have far to walk. Every phone counts
   down by itself, so nobody needs the Wi-Fi at the moment of the start.
5. Check that every phone counts down before people walk away. If you must cancel, do it now: a phone that is out of
   range does not hear it.

![The LOBBY: two teams, and who is ready](/shots/mc-guide-lobby.jpg)

### 5. Play

Leave the laptop and go and play. Each phone runs its own tagger, so the match goes on with no Wi-Fi. A phone
that is out of range keeps its score and sends it later. Tell the players to keep
the phone unlocked with the app on the screen, and not to take calls. A locked phone pauses the clocks on the game screen.

### 6. Get the result

Walk back to the laptop, all of you. The phones send their scores, and Mission Control waits for them before it names the
winner. In most games it waits 2 minutes at most, or until you press **FINALISE** twice. A player whose phone still reads **NOT LINKED** taps
**CONNECT AND SYNC**.

![The recap in Mission Control: the winning team, the score, and 8 of 8 phones synced](/shots/mc-guide-recap.jpg)

To play again, press **PLAY AGAIN**, then **CONTINUE TO KIT**, and get everyone ready again. At the end of the day, wait until every phone has sent its scores, then switch the
taggers off.

[Running a match](/docs/run-a-game/) has the details: what Mission Control does during a match, how it settles a late
score, and the files that it keeps.

## Fix a problem

| What you see | Try this first |
|---|---|
| A tagger does not join | Look at its headset. Switch it on, switch the tagger off and on, then push again. |
| No phone finds Mission Control | Put the laptop and the phones on the same Wi-Fi, then scan the code. Then check the [Wi-Fi bands](#set-up-the-wi-fi). |
| A phone reads NOT LINKED after the match | Walk back to the laptop and tap CONNECT AND SYNC. |
| *Phone off field Wi-Fi* on a tagger's card | That phone is on another network. In **ARMORY**, press **SHOW WI-FI CODE** and scan it with that phone's camera. |
| A tagger is called Tactix2 again | Someone opened Callsign on it. [Give it its name back](/docs/run-a-game/#when-something-goes-wrong). |
| There is no winner yet | A phone or a hill has not reported. Bring it back to the Wi-Fi. |

More help: [when something goes wrong](/docs/run-a-game/#when-something-goes-wrong) in a match, the
[questions and answers](/faq/), and [faults in the tagger itself](/manual/fix/).
