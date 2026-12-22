# Privacy policy
Last verified: 2026-12-20

This policy covers the Open BRX Laser Tag phone app and Mission Control, the laptop program, both from the Open BRX
project. Open BRX is free, open-source software. It has no accounts, no ads, no analytics and no tracking.

## What the developer receives

Nothing. The app and Mission Control send no data to the Open BRX developer. No company receives the data sent
during play, except that the internet backup, when a host turns it on, runs through Cloudflare (see below). Your
phone's own backup can keep the app's settings (see *What stays on your phone*). The only way data
reaches the developer is a bug report that a host chooses to file in public on GitHub (see *Bug reports*).

## What the phone app sends, and to whom

The app talks to two things you choose: your tagger, and the Mission Control that the host of your game runs on a
laptop.

- **To your tagger, over Bluetooth:** game settings and commands. The tagger sends back shots, hits and its state.
- **To the host's Mission Control:** your player name, a random id that the app makes for itself, the name of your
  tagger, what happens in the match (shots,
  hits, kills, respawns, pickups), your phone's make and model, its battery level, the app version, and a
  diagnostic log of the app. Mission Control uses this to run the match and show the results.

- **To an app you pick, only when you ask:** the app's diagnostic log, through your phone's share menu.

The phone and Mission Control talk over the game's local Wi-Fi. If the host turns on the internet backup and your
phone loses the Wi-Fi, the same data goes to that Mission Control through a Cloudflare tunnel that the host starts.
Cloudflare carries the traffic; it does not receive it as a customer of Open BRX.

## Permissions the app asks for

- **Bluetooth (Nearby devices):** to find and control your tagger.
- **Location, on Android 11 and older only:** those Android versions cannot scan for Bluetooth devices without it.
  The app does not read your location.
- **Local network (iOS):** to find and talk to Mission Control on the game Wi-Fi.
- **Camera:** to scan the Mission Control join code. The app does not save or send camera images.
- **Notifications (Android):** the app lists this permission for a planned status notice, but it does not ask for
  it today.

## What stays on your phone

The app stores its settings on your phone: the Mission Control it last joined, your player name, its key for that
Mission Control, your recent match results and its own diagnostic log. The Android app turns off Google's app
backup, so these do not go to your Google Drive. On an iPhone they are part of your own iCloud or computer backup,
like any app's settings, and restoring that backup brings them back. Otherwise, uninstalling the app deletes them.

## What Mission Control stores

Mission Control keeps each session on the host's laptop, in the `.brx-mcp` folder of the host's home folder: the
players, the matches and the phone logs. The host controls that laptop and that data. To have your data deleted, ask
the host. Mission Control sends this data nowhere else. The start script asks GitHub whether a newer version
exists, and that request carries no game data.

## Bug reports

A host can make a bug report zip (`./start.sh --report`) and attach it to a public GitHub issue. Mission Control
replaces player names, tagger names, network names, addresses and keys in the zip before it is written. The host
attaches the zip by hand: nothing is sent without that action.

## Children

The app has no accounts and collects nothing for the developer. Laser tag hosts set their own age rules.

## Changes and contact

This page changes with the software; the date at the top is the last change. Ask questions or report a privacy
problem on [GitHub](https://github.com/tony99nyr/open-brx/issues).
