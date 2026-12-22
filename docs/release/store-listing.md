# Store listing draft (Google Play and the App Store)

Updated: 2026-12-22. A draft for Tony. Nothing here is submitted. The privacy policy is the site page
[`docs/platform/privacy.md`](../platform/privacy.md), served at `https://open-brx.iamrossi.workers.dev/privacy/`.
The steps of a store build are in [`app/RELEASING.md`](../../app/RELEASING.md).

## The store name

**Open BRX Laser Tag** in both stores (18 characters; both allow 30). The label under the icon is **Open BRX**
(`appName` in `app/capacitor.config.json`). Tony chose it on 2026-12-22.

The risk: both stores can refuse another company's brand in an app name without permission (Apple guidelines
4.1(c) and 5.2.1, and the Google Play impersonation and intellectual-property policies), and "BRX" is Battle
Company's product name. If a store refuses it, list the app as **Open Laser Tag**, and name BRX only in the
description as "for Battle Company BRX taggers". The display name can change later. The package id
`com.openbrx.companion` and the bundle id are fixed by the first upload.

## Open decisions for Tony

1. **The Data safety answers** (Google Play), below: option A or option B.
2. **The support contact.** Both stores show a support link, and Apple requires one. Draft: the GitHub issues page.
   Apple and Google can also show a developer email publicly. Choose whether to give one.

## Short description (Google Play, 80 characters or fewer)

> Run open-source laser tag games on your BRX tagger: HUD, game modes, loadouts.

(79 characters)

## Subtitle (App Store, 30 characters or fewer)

> Open-source laser tag HUD

## Full description

> Open BRX Laser Tag is the phone half of Open BRX, a free, open-source way to run laser tag games on Battle Company
> BRX taggers. Mount the phone on the tagger's rail. The app connects to the tagger over Bluetooth, sets it up for
> the game, and shows a heads-up display while you play.
>
> A host runs Mission Control, the free Open BRX laptop program. Each player's phone joins the host over the game's
> Wi-Fi. The host picks the mode, the teams and the loadouts, and starts the match. The phones then run the game
> on their own: Mission Control does not need to stay connected for the match to keep score.
>
> What you get:
> - A live HUD: health, shield, ammo, the weapon in your hand, the score and the time left.
> - Team Deathmatch, Free For All and King of the Hill.
> - Loadouts with a primary, a secondary and a perk, from an arsenal of weapons balanced against each other.
> - Respawn, pickup and hill stations, from a spare phone or a small station box.
> - The match results and a kill feed on every phone after the whistle.
> - Easy Reload, for players who cannot work the reload lever.
>
> What you need:
> - A Battle Company BRX tagger and headset for each player.
> - A laptop running Open BRX Mission Control (Windows, macOS or Linux), from https://open-brx.iamrossi.workers.dev/download/
> - A Wi-Fi network for the game. It needs no internet.
>
> Open BRX controls the tagger only through its standard Bluetooth commands. It never changes the tagger's firmware.
> The Bluetooth protocol was first worked out by LaserTagMods (JEDGE and JBOX); Open BRX builds on their work.
>
> Open BRX is an independent community project. It is not made by, sponsored by or affiliated with Battle Company.
> BRX is a product of Battle Company.
>
> Source code (MIT licence): https://github.com/tony99nyr/open-brx

Check before submission: each feature in the list must ship in the uploaded build. The stations line needs the
station box or a spare phone in utility mode.

## Keywords (App Store, 100 characters or fewer)

> laser tag,lasertag,BRX,tagger,HUD,game host,team deathmatch,king of the hill,outdoor game

Remove `BRX` if the name decision takes it out of the name for trademark reasons.

## Category and rating

- Category: Games > Action (Play), Games > Action (App Store). Alternative: Sports.
- Content: the app shows weapon names (rifles, shotguns, grenades) and "kill" counts in a laser tag game. There is
  no blood, no realistic violence, no chat, no user-generated content shared between users, no purchases and no
  ads. Answer the IARC (Play) and Apple age-rating questionnaires from these facts. Expected result: a low rating
  with a note on cartoon or fantasy violence; the questionnaire result decides, not this draft.

## Data safety (Google Play)

The app sends data only to the Mission Control that the host runs (`privacy.md`), never to the developer. Google
defines collection as data sent off the device by the app, so the form needs one of two answers. This is Tony's
call; option A is the safer answer if review asks.

**Option A (declare it):**
- Data collected: Personal info > Name (the player name); App activity > Other actions (match events); App info and
  performance > Diagnostics (the app log, the phone model, the battery level); Device or other IDs (the app's own
  random node id).
- Purpose: App functionality, for all four. Optional: no (a match needs them).
- Shared with third parties: no.
- Encrypted in transit: no. The local Wi-Fi link is plain `ws://`; only the internet backup runs over TLS.
- Deletion: the user asks the host, who holds the data on the host's laptop. The app deletes its own data on
  uninstall.

**Option B (declare none):** "No data collected", with the reasoning that the data goes only to a server the user
chooses on the local network, not to the developer. Google can reject this reading.

Both options: no data shared, no ads, no account, no account deletion URL needed (the app has no accounts).

## App Privacy (App Store)

Apple's label counts data that the developer or its partners collect. The developer receives nothing, so the
expected answer is **Data Not Collected**. The privacy manifest (`app/scripts/ios/PrivacyInfo.xcprivacy`) says the
same. Tony confirms this in App Store Connect.

## Notes for the reviewers

Both stores test the app by hand, and the app needs a BRX tagger and Mission Control to do anything. Give the
reviewers:

1. A demo video (2 to 3 minutes): Mission Control on a laptop, a phone joining it, the phone pairing with a tagger,
   a short match, and the results. Google Play also wants a video for the foreground-service declaration if the
   build declares a `connectedDevice` service.
2. The text: "This app controls a Battle Company BRX laser tag tagger over Bluetooth and needs a laptop running the
   free Open BRX Mission Control on the same Wi-Fi. The video shows the full flow. Without a tagger, the app opens
   to its connect screen."
3. Whether to add a reviewer demo mode is an open question: the app has a scripted demo for development
   (`www/index.html?demo`), but no control in the app starts it.

## Screenshots

The site generator already renders HUD screenshots (`site/shots/`). The stores want their own sizes: Play phone
screenshots (16:9 landscape works) and App Store 6.9-inch and 6.5-inch iPhone sets. Render them from the HUD stage
(`cd app && npm run ui:stage`) at the store sizes. This is a desk task, but the stills show the UI, so Tony picks
the frames.
