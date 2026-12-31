# What's in Open BRX
Last verified: 2026-12-30

Open BRX is a beta. This page lists what it does today, and how well each part is tested.

| Label | What it means |
|---|---|
| **Played** | People have used it in a real match, outdoors, with several players. |
| **Bench** | It works on real taggers in a small test. It has not had a proper match yet. |
| **New** | It is built and passes our automatic tests. It has not been tried on real taggers. |

The largest match so far had four players.

## Game modes

| Mode | What you do | Tested |
|---|---|---|
| Team Deathmatch | Two teams. The team with the most kills wins. | **Played** |
| Free-for-all | Everyone for themselves. | **Played** |
| King of the Hill | Stand on the hill to score for your team. The hill is a spare phone. | **Played** |
| Domination | Three hills. Each one you own scores, even after you walk away. | **Bench** |

The rules of each mode are in [Modes and game setup](/docs/modes/).

## Weapons and perks

| Feature | What it does | Tested |
|---|---|---|
| Eleven starting weapons | Rifles, a shotgun, snipers and sidearms. Pick a primary and a secondary. See [the arsenal](/arsenal/). | **Played** |
| Rocket Launcher and Rail Gun | You cannot start with them. You pick them up from a station in the match. | **Bench** |
| Four perks | Body Armor, Extended Mags, Fast Hands and Armor Piercing. | **Bench** |
| Easy Reload | The orange ALT button reloads, for a player who cannot work the reload lever. | **Bench** |
| Host rules | The host lets players choose their own weapons and perks, or chooses for them. | **Played** |

## Health and respawn

| Feature | What it does | Tested |
|---|---|---|
| Standard | Health and armour. | **Played** |
| Shields | Health and a shield that refills when you stay out of trouble. | **Played** |
| Hardcore | Health only. A few hits and you are down. | **Bench** |
| Timed respawn | You come back after a delay. | **Played** |
| Respawn station | You walk to your team's station to come back. | **Bench** |

## On the player's phone

| Feature | What it does | Tested |
|---|---|---|
| Live display | Your health, ammo, weapon and the match clock. | **Played** |
| Voice and medals | The tagger calls out kills, streaks and the end of the match. | **Played** |
| Play without Wi-Fi | Walk out of range and your game carries on. Your score is sent when the phone is back on the Wi-Fi. Some phones did not rejoin by themselves. | **Played** |
| Play over mobile data | The phone reaches the laptop over the internet when it is off the field Wi-Fi. | **Played**, small matches |
| CONNECT AND SYNC | One button gets a phone back on the Wi-Fi and sends its score after the match. | **New** |
| Android app | Android 7 or later. Get it from the [download page](/download/). | **Played** |
| iPhone app | iOS 16.2 or later. In open beta on [TestFlight](/download/#ios). In December 2026 we played small test matches with it on real taggers. | **Bench** |

## For the host

| Feature | What it does | Tested |
|---|---|---|
| Mission Control | Set up the game on a laptop, start every phone together, and see who won. | **Played** |
| Join by QR code | A player scans one code to join. | **Played** |
| Results and awards | The final score, each player's numbers and the awards. | **Played** |
| Night games | Dimmer lights on the tagger and headset for playing after dark. | **Played** |
| Saved games | Keep a set-up you like and run it again. | **Bench** |
| Spare phone as a station | A [hill, a respawn station or a powerup](/docs/stations/): rockets, rail gun, overshield or ammo. | Hill **Played**, others **Bench** |
| M5StickS3 as a station | A small board that you flash yourself. It does the same job as the spare phone. | **Bench** |
| Name your taggers | Give each tagger the code on its headset sticker, over USB. | **Bench** |

## Known problems

- **A tagger can stop in a match.** The app said **YOUR GUN HAS STOPPED** four times in eight matches on
  6 December 2026, and we do not know the cause yet. Turn the tagger off and on again, and leave the app
  open. The app then puts you back in. We tried that once on a working tagger, and it took about 24 seconds. We have
  not tried it on a tagger that stopped by itself.
- **A weapon swap or a reload can go wrong.** The phone and the tagger can disagree about the weapon in your
  hand, or its ammo. We are still testing the fix.
- **How close you must stand to a hill is not well measured.** Grass and bodies make the range shorter.
- **We have not tested more than four players.** If you run a bigger game, please tell us how it went.

## Not there yet

- Infection, Last Man Standing and Extraction. The rules are written, but Mission Control does not offer
  them yet.
- Capture the Flag, and planting a bomb.
- The App Store (in review) and Google Play.

Found a problem, or played a match? Tell us on
[GitHub](https://github.com/tony99nyr/open-brx/issues).
