# The BRX, unlocked.

Open source software that turns stock Battle Company BRX taggers into a hosted game system. A laptop writes the match. A phone rides each tagger. No subscription, no venue Wi-Fi during play, and the tagger firmware stays exactly as it shipped.

- [Get the app](/download/)
- [Read the BRX manual](/manual/)

```data
highlight
```

```data
counts
```

## What is this?

### A BRX is a laser tag gun. Open BRX is the software that runs the game.

The Battle Company BRX is a rifle-shaped laser tag gun with a wireless sensor headset, sold by [Battle Company](https://battlecompany.com/) and built like it walked out of Halo: infrared shots, real hit sensing, a scope you sight in yourself, a speaker full of sounds. Battle Company built it as a serious system for home players, not a toy. Out of the box it plays a handful of built-in games from its own menu. Open BRX is free, open-source software that takes over the game: a laptop keeps score and sets the rules, a phone on each tagger shows the player what is happening, and the tagger firmware stays exactly as it shipped.

## Mission Control

### Write the game. Muster the taggers. Start. Recap.

Mission Control runs on the laptop. It sees every tagger's headset, battery and link before anyone walks out, holds your favourite games, arms the phones and counts down the start. Then it steps back. Each phone runs its own tagger, so the laptop can be out of range and the match keeps going.

![Mission Control readiness board: eight taggers with headset, battery and link state for each](/shots/mc-armory.jpg)

- **Readiness board.** A headset that is off, a battery that is low or a phone that is missing shows up before the match, not during it.
- **Pick or write the game.** Start from a stock mode. Set the rules and who carries what. Save it under a name. Games run outdoors.
- **The match, added up.** Scores, kills and the winner, collected from every phone as it comes back into range. Export the sheet.

![Pick the game: one choice per row, and your favourites](/shots/mc-games.jpg) ![Kit: assign taggers, teams and loadout policy](/shots/mc-kit.jpg)

## The HUD

### Your phone, on the tagger.

The Open BRX app holds the Bluetooth link to one tagger and shows what the tagger cannot: health and armour, ammo and reserve, the clock, the weapon in hand, who is on the net. It picks the loadout, calls the hits, and tells you when you redeploy.

![Live HUD: health, rounds, the match clock, weapons hot](/shots/hud-live.jpg)

![Loadout picker: browse the arsenal and try a weapon on the real tagger](/shots/hud-loadout.jpg) ![Down screen: who got you and the redeploy count](/shots/hud-down.jpg)

- **Loadout.** Primary, secondary and a perk. Browse the arsenal, read the numbers, and fire a try-out on the real tagger before you commit.
- **Down.** Who got you and how long until you redeploy. A slow flash marks you as down, and the tagger stays silent until the count ends.

## Game modes

### Every rule yours.

Play the defaults or change the cap, the clock, respawn, health, armour and what each slot may carry. Save it. Modes are open source, and new ones are welcome.

```data
modes
```

## Arsenal

### The whole arsenal. Three slots.

Every player carries a primary, a secondary and a perk. The weapons in the game fall into five classes. Two weapons, the rocket launcher and the rail gun, are pickups: you take one from a station during the match. Each weapon is written to the tagger as its own data, not firmware: fire mode, rate of fire, damage, magazine, reload and swap delay. That is why a shotgun, a sniper rifle and a charge rifle feel like different weapons on the same tagger.

Four perks fill the third slot. Body Armor gives you more armour, but it slows your reload. Armour Piercing sends your primary straight through armour and shields, but it hits for less.

- [See every weapon](/arsenal)

```data
roles
```

```data
huddemo
```

## brx-mcp

### Talk to your tagger.

brx-mcp is the instrument underneath everything. A Python command line and an MCP server that drive a BRX over Bluetooth from a Windows or Mac laptop. Scan, identify, listen. Read firmware, battery and health. Write custom weapons. Search and play the 2,477 sounds on the gun. Capture and replay the IR word with the ESP32 rig.

```
# find every tagger in range, then read one
$ python -m brx_mcp scan
  FE:AD:FD:XX:XX:XX  rssi=-58  name='Tactix2-XXXX'
  FE:AD:FD:XX:XX:XX  rssi=-71  name='Tactix2-XXXX'
$ python -m brx_mcp fleet
  Tactix2-XXXX         fw=v4.32     batt=  7.9V          ping=  40ms rssi=-58

# or let an agent drive the bench over MCP
> scan for taggers and read every battery
tools: scan · connect · send · wait_for · diagnostics · panic
```

brx-mcp also speaks MCP, the protocol AI agents use to call tools. So an agent can run the bench with you: find the taggers, read the batteries, fire a test shot and read what came back.

## Objectives

### A control point: presence, or a grenade you shoot.

![A BRX smart grenade in hill mode, lit](/photos/grenade.jpg)

A King of the Hill or Domination point is presence: a spare phone or an M5StickS3 sits on the objective and sends a Bluetooth beacon, and each player's phone knows when its player stands inside the circle. A BRX smart grenade in hill mode also works as an objective, shot rather than stood on: the taggers already see its beacon, so possession is read off the player's own tagger, with no base, no extra hardware and no firmware change. You set it through the Mission Control API. The same presence idea gives you respawn points: a spare phone works as one.

## The kit

### A tagger, a headset, a phone and a mount.

Everything a player carries. The tagger and headset are stock Battle Company BRX. The phone is an Android phone or an iPhone with Bluetooth, running the Open BRX app. The mount is an ordinary rail phone clamp. The tagger firmware stays exactly as it shipped.

![The kit laid out: BRX tagger, headset, phone with the HUD, and the rail mount](/photos/kit.jpg)

## The BRX manual

### Everything known about the BRX. One place.

Hardware, operation, gameplay, sound, repairs and the full developer protocol, gathered from Battle Company's documents, the community and the bench, and written once. Searchable, including by command.

```data
manual
```

- [Open the manual](/manual/)

## Open source

### Open source. Stock firmware. Yours to run.

- **MIT licensed.** Run it yourself, change it, ship your own modes and sound packs.
- **Nothing flashed.** Everything goes over the tagger's Bluetooth serial protocol. Your taggers still work with everything else.
- **Field ready.** Start on a travel router or a laptop hotspot. Players walk out of range and the game keeps running on the phones.
- **Credit.** Protocol discovery: LaserTagMods (JEDGE / JBOX). Open BRX is independent and not endorsed by Battle Company.

## Get it

### Two downloads and a repository.

```data
release
```
