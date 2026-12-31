# Questions and answers
Last verified: 2026-12-30

Short answers to the questions people ask first about Open BRX. Where there is more to say, a link takes
you to the full page.

## The basics

### What is Open BRX?

Free software that runs laser tag games on Battle Company BRX taggers. You set up the game on a laptop. Each
player clips a phone to their tagger. The phone shows health, ammo and the clock, and the laptop adds up the
score. The [home page](/) shows it in pictures.

### What do Mission Control, the app and brx-mcp each do?

- **Mission Control** runs on the host's laptop. It sets up the match, starts it and shows who won.
- **The Open BRX app** runs on each player's phone. It connects to one tagger and runs that player's game.
- **brx-mcp** is a toolbox for people who want to test, repair or tinker with a tagger. You do not need to
  learn it to play.

### How is it different from Callsign?

Callsign is Battle Company's own app, and a phone is the host. With Open BRX, a host sets up the
whole match on a laptop, and the results come back to one screen. Open BRX also has its own weapon balance, saved
games and phones that work as hills. It needs more setting up: a laptop and a Wi-Fi router.

### What does it cost?

Nothing. There is no subscription and no paid version, and you do not sign up to host or play. You need your own
taggers, phones and laptop.

### Is it made by Battle Company?

No. Open BRX is an independent project, and Battle Company does not endorse it. For help with Open BRX, ask us on
[GitHub](https://github.com/tony99nyr/open-brx/issues), not Battle Company.

### Is it finished?

It is a beta. People have played real matches with it, but some parts have only had a small test. The
[feature list](/docs/features/) says how well each part is tested, and lists the problems we know about.

## Will it work with my gear?

### Where do I buy a BRX, and what else do I need?

[Battle Company sells the BRX new](https://battlecompany.com/product-category/brx/), one at a time or in packs. Each
BRX comes with a headset, a red dot scope, batteries and chargers. You need one BRX for each player.

**Check the generation before you buy, new or used.** You need a Gen2 or a Gen3, because the app cannot connect to a
[Gen1](/manual/hardware/#generations-which-brx-do-you-have). The shop pages do not say which one you get, so ask before
you order. If you buy a used BRX, also make sure that it comes with a headset that works with it.

For a normal match you also need a phone and a mount for each tagger, one laptop and a Wi-Fi router. In a small game, the
laptop's own hotspot can replace the router. Battle Company sells a
[phone bracket](https://battlecompany.com/product/48301b/) separately, and an ordinary rail phone clamp works too. The
answers below say which phones and laptops work.

Open BRX is independent of Battle Company and earns nothing from these links.

### Which taggers work?

Battle Company BRX taggers that use Bluetooth Low Energy, which are Gen2 and Gen3. The app cannot connect to a
Gen1, because Gen1 uses an older kind of Bluetooth. See
[how to tell which one you have](/manual/hardware/#generations-which-brx-do-you-have). We have not tested any
other make or model.

### Do I need the headset?

Yes. A BRX does not join a game without its headset switched on and paired. If a tagger does not
join, check the headset first.

### Which phones work?

- **Android:** Android 7 or later, with an up-to-date Android System WebView (111 or later). Get the app from the
  [download page](/download/).
- **iPhone:** iOS 16.2 or later. The app is in open beta on TestFlight. The
  [download page](/download/#ios) has the link. It has had much less testing than Android.

An Android phone and an iPhone can play in the same match. We have tried that with two players.

### Does every player need a phone?

Yes: one phone for each tagger. The phone holds the Bluetooth link to its tagger, and that link is too short to run
a game from one laptop.

### Which laptop do I need?

A Windows, macOS or Linux laptop. Mission Control talks to the phones over Wi-Fi, so a normal match does not need
Bluetooth on the laptop. To name your taggers you need Bluetooth and a micro-USB data cable.

### Do I need extra hardware?

A phone mount for each tagger and a Wi-Fi router. A small battery travel router is a good choice, and the laptop's
own hotspot works for a small game. You do not solder anything or open the tagger. Hills, respawn points and powerups
can be [spare phones](/docs/stations/).

### How many people can play?

Bring at least two. The largest match so far had four players. The software allows up to 63, but nobody has tried
a game that big. If you run a larger one, please tell us how it went.

## Is it safe for my tagger?

### Does it change my tagger's firmware?

No. Open BRX never changes the firmware. It sends game settings over Bluetooth, and switching the tagger off
clears them. If you give the tagger a name, the name stays.

### Can I still use the menu games and Callsign?

Yes. Switch the tagger off and on. That clears the Open BRX match, and your headset pairing and menu settings
stay. One thing to know: Callsign resets the name you gave the tagger.

### Does it affect my warranty?

We do not know, so ask Battle Company. Open BRX does not open the tagger or change its firmware.

### Is the infrared safe for eyes?

Battle Company rates the BRX as a Class 1 device, the lowest laser class. Open BRX does not change the infrared
hardware. Follow Battle Company's own safety instructions.

## Getting started

### Can I try it without a tagger?

Yes. Run the [start script](/docs/install/#quick-start) with `--demo`. Mission Control opens with eight pretend
players, and you can run a whole match. You can also try the phone screen on the [home page](/#arsenal).

### How do I set it up?

1. At home, install the app on each player's phone.
2. On the laptop, download Open BRX and run the start script. It helps you install what is missing, then opens
   Mission Control.
3. Put the laptop and the phones on the same Wi-Fi.
4. Switch on each tagger and its headset.
5. In the app, tap **SET MY GUN** and pick your tagger. If the phone does not find Mission Control by itself, scan
   the QR code.
6. In Mission Control, give each player a team and pick the game. Start when everyone is ready.

[Install](/docs/install/) covers the laptop, and [Host a game day](/docs/host/) has every step of the day.

### Do I need to know how to code?

No. On Windows and Mac you double-click a file to start Mission Control. Naming your taggers does need a
command, which you can copy from the guide.

### Why does Android warn me about the app?

Android asks before it installs an app from outside the Play Store, and Open BRX is not in the Play Store yet. The
[download page](/download/) shows how to install it.

### Why does the app ask for my location?

Only Android 11 and older ask. Those versions need it to find Bluetooth devices, and Location must be switched on.
The app does not read where you are.

### Should I name my taggers?

It is worth doing once. Stock taggers all have almost the same Bluetooth name, so your own name tells you which one
is which. Use the code on the headset sticker. Here is
[how to do it](/docs/host/#set-up-your-taggers-once). You can play without it.

### Do the app and Mission Control need the same version?

Not exactly, but use the newest one on every phone. Mission Control tells you when a phone is out of date. Update
that phone before you play.

## Playing

### Which games can I play?

Team Deathmatch, Free-for-all, King of the Hill and Domination. Domination has had two small matches on
real taggers so far, and none outdoors. See [the rules](/docs/modes/).

### How do I know my headset is ready?

Switch on the tagger, then the headset. Wait until the rainbow lights stop and it shows the team colour. The headset
goes dark when the match starts, and that is normal.

### Do we need internet at the field?

No. You need it to install, and then the match runs on your own router. There is an optional
[internet backup](/docs/host/#the-internet-backup-backhaul) for phones that have mobile data.

### What happens when I walk out of Wi-Fi range?

You keep playing. Your phone runs your game by itself and saves your score, then sends it when it is back on the
Wi-Fi. Some phones do not rejoin by themselves. If yours does not, pick the game's Wi-Fi in the phone's settings
after the match.

### Can I lock my phone during a match?

No. Keep the phone unlocked with Open BRX on the screen. Turn on Do Not Disturb first, so a call does not get in
the way.

### Why is there no winner yet?

The player who was hit records the kill. So Mission Control waits for every phone and hill before it names the
winner. Bring them back to the Wi-Fi. The wait is usually two minutes at most, and the host can end it sooner.

### Can we play indoors?

The games are set up for outdoors. Indoors, shots can bounce off walls, and the taggers are loud.

### Can kids play?

That is up to the host. The host can give a player more health, and **Easy Reload** puts reload on a button for
anyone who cannot work the lever. That player then carries one weapon.

### Can we play with uneven teams?

Yes. One against three works, and the host can give the smaller side more health.

### Can I change the weapons and rules?

Yes. Before the match, the host sets the time, score limit, health, respawn and who picks the weapons. Save it as a
favourite to use it again. To change how much damage a weapon does, you edit the project's files.

### Can I use a spare phone as a hill?

Yes. A spare Android phone can be a hill, a respawn point or a powerup, and it needs no tagger. See
[how to set it up](/docs/stations/).

### Can I save the scores?

Yes. The host can export a finished match as a file that opens in a spreadsheet.

## When something goes wrong

### My tagger does not join the game

Look at the headset. A slow rainbow blink means that it is not connected. Fix that, switch the tagger off and
on, and try again.

### My phone does not find Mission Control

Check that the phone and the laptop are on the same Wi-Fi, and that it is not a guest network. Then scan the QR
code. Some home routers keep their Wi-Fi bands apart:
[here is the fix](/docs/host/#set-up-the-wi-fi).

### The app says my gun has stopped

Leave the app open and switch the tagger off and on. This is a [known problem](/docs/features/#known-problems),
and we are still looking for the cause.

### My tagger is broken, even without Open BRX

The manual has a page for [faults and repairs](/manual/fix/). It covers a tagger that does not fire, has no
sound, or does not charge.

### How do I charge everything?

The tagger charges through its round port with its own charger. The headset charges over USB. The micro-USB port on
the tagger is for data only. The manual has [the details](/manual/operate/#charging-and-batteries).

### How do I report a bug?

In Mission Control, open **Report a problem** and make a report. Look through the file for private details, because
the report is public. Then open the GitHub form, attach the file and post it. You need a GitHub account.

## The project

### What data do you collect?

The project collects nothing: there are no accounts, ads or tracking. The app sends match data and its log to your
host's laptop. If the host turns on the internet backup, that traffic goes through Cloudflare. See the
[privacy policy](/privacy/).

### What is MCP, and do I need it?

MCP is a way for AI assistants to use tools. With it, an assistant can help you test a tagger: read its
battery, play a sound or check a hit. You do not need it to play.

### Can I help?

Yes. Play a match and tell us how it went: that helps most. You can also report bugs, suggest ideas or send code
on [GitHub](https://github.com/tony99nyr/open-brx). The code is free to use and change under the MIT licence.

### Who worked out how the BRX talks?

LaserTagMods, the people behind JEDGE and JBOX, did the first work on the protocol. The
[credits](/credits/) name everyone.
