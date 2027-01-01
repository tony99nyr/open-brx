# Open BRX highlight video

This folder contains the source for a silent landing page video.
The video has 17 scenes. Its planned duration is 55 seconds at 30 frames per second.
The landscape cut is 1280 by 720 pixels. The square cut is 720 by 720 pixels.
Both cuts use the same scenes, UI crops and captions.

## Build

Use Node.js and the installed Playwright package in `site/node_modules`.
Use its installed Chromium browser. The build also needs ffmpeg and ffprobe.
The build finds `ffmpeg` and `ffprobe` on `PATH`.
Set `FFMPEG` to use another ffmpeg. ffprobe then comes from the same folder, unless `FFPROBE` is set.
ffmpeg must have the `libx264` and `libvpx-vp9` encoders.

Run from the repository root:

```sh
node site/video/build.mjs
```

To build one cut, use one of these commands:

```sh
node site/video/build.mjs --only=landscape
node site/video/build.mjs --only=square
```

Add `--keep-frames` to keep all frames and UI captures.
The inputs must already exist in `app/www/` and `webapp/mc/dist/`.
The script does not build either app. It does not connect to taggers or a live server.
Set `VIDEO_MC_PORT`, `VIDEO_HUD_PORT` or `VIDEO_PORT` to select a local port.
An unset variable uses port 0. The operating system selects a free port.
The servers bind to loopback only. Other network requests are blocked.
The script imports the static server from `site/shots.mjs`.
It serves `site/public/fonts` at `/fonts`, as the deployed site does.
Font and frame input waits have time limits.

## Output

The script writes to the ignored `site/video/out/` folder:

- `highlight-16x9.mp4`, `highlight-16x9.webm` and `highlight-16x9-poster.jpg`
- `highlight-1x1.mp4`, `highlight-1x1.webm` and `highlight-1x1-poster.jpg`
- `manifest-landscape-square.json`, or a manifest for the selected cut

MP4 uses H.264, `yuv420p` and `+faststart`.
WebM uses VP9 and `yuv420p`. Neither file has an audio track.
The target is less than 3 MB per video. The build fails at 5 MB.
It also fails if a poster is 150 KB or larger. These limits use decimal bytes.
The script publishes files only after all requested cuts pass the output checks.

Temporary files use a unique folder under `out/tmp/`.
The script removes that folder after success unless `--keep-frames` is set.
It keeps the folder after failure and prints its path.
With `--keep-frames`, each cut has all 1650 frames and one JPEG per scene.
The manifest records source hashes, tool versions, capture states and output sizes.
It also records the crop boxes, capture scale, screen opacity and visible demo names.
An exclusive lock stops concurrent builds from writing to the same output folder.
After a forced stop, check that no build is active before you remove `out/.build.lock`.

## Scenes and claims

Each caption restates a claim in `docs/platform/index.md`.
The build checks that the literal source anchor of each caption is still on that page.
The mode caption names no count: a new mode must not make the committed video false.
The scene shows one region per mode from `modes(repo)` in `site/lib/facts.mjs`.
The raw UIs retain their fixture values. These are not marketing counts.

| Time | Duration | Source | Caption | Landing section |
| --- | --- | --- | --- | --- |
| 0 to 5 s | 5 s | Hero photo | A phone rides each tagger. | Hero |
| 5 to 9 s | 4 s | MC readiness cards | Check every tagger before play. | Mission Control |
| 9 to 13 s | 4 s | MC mode choices | Pick a game mode. Your rules. | Game modes |
| 13 to 17 s | 4 s | MC roster, team and loadout controls | Set teams and loadouts. | Mission Control |
| 17 to 20 s | 3 s | MC push config or arm control | Prepare the phones for play. | Mission Control |
| 20 to 23 s | 3 s | HUD `loadout-primary` | Choose your loadout. | The HUD |
| 23 to 26 s | 3 s | HUD `live` | Health. Armour. Ammo. | The HUD |
| 26 to 29 s | 3 s | HUD `live-hit` | See each hit. | The HUD |
| 29 to 32 s | 3 s | HUD `down` | See when you redeploy. | The HUD |
| 32 to 35 s | 3 s | HUD `armed` | Your phone runs your tagger. | Mission Control |
| 35 to 38 s | 3 s | Assault rifle photo | Every weapon is its own data. | Arsenal |
| 38 to 41 s | 3 s | Shotgun photo | Different weapons. Same tagger. | Arsenal |
| 41 to 43 s | 2 s | Charge rifle photo | Different weapons. Same tagger. | Arsenal |
| 43 to 46 s | 3 s | Hero photo | Nothing flashed. | Open source |
| 46 to 49 s | 3 s | Title card | Open source. MIT licensed. | Open source |
| 49 to 52 s | 3 s | Credit card | Protocol discovery: LaserTagMods; JEDGE / JBOX | Open source |
| 52 to 55 s | 3 s | Hero photo with end title | Open BRX; Get the app | Hero |

The closing three scenes total 9 seconds.
All UI holds last 3 to 4 seconds. The build checks these limits and the 50 to 65 second total.
The credit and its names appear together. The end title and call to action appear together.
The end card has a larger title and a bordered call to action. It has no path text.
All authored captions have eight words or fewer. They use British English and no em dashes.

## UI captures and layout

MC uses the real built UI at `?mock`, with a 1280 by 1000 CSS pixel viewport (tall enough for every crop).
The HUD uses the real stage harness at `?demo&stage=...`, with an 891 by 411 viewport.
Both use `deviceScaleFactor: 2`. Output pages use scale 1.
The browser clock and random seed are fixed for the UI captures.
The script advances app timers and finishes finite CSS animations before capture.
The HUD stage, pending replies and game phase must pass the state checks.
The hit capture must show less health or armour than the live capture.
The armed capture replaces the redeploy wipe. It must have the `armed` game phase.

MC has a 250 ms `scanIn` entry fade in `webapp/mc/src/styles.css`.
Advancing app timers alone does not finish this CSS animation.
The capture now finishes it and checks that screen opacity is at least 0.99.
It also rejects an open dialog. It retains the UI's intentional disabled and stale row opacity.
The cause of the dim round 1 pixels still needs a browser check.

The crop targets are in `scenes.mjs`:

- Readiness: the first two gun cards, in the UI's problem-first order.
- Modes: each mode button. The number of buttons must match the site facts.
- Kit: the first three roster rows, the team controls and the three loadout slots.
- Lobby: the push config or arm control, with space around it.

The script scrolls each target into view. It fails if a target is missing or clipped.
It takes separate crops from the same screen without changing its data or layout.
Both cuts show the same crops with `object-fit: contain`.
Readiness cards sit side by side. Kit shows the roster and teams beside the loadout rail.
Landscape mode choices use two columns. Square mode choices use one column.
The HUD retains its full screen. Captions sit below all UI images.
The build checks caption overflow and the space between images, captions and the demo label.

`DEMO PLAYERS` appears only when a UI crop contains a fixture callsign.
It sits in a separate top margin, away from the image frame.
Hero photos and title cards have no badge, as requested in round 2.
Every scene replaces all body classes and images. No badge or transform carries to the next scene.
The manifest lists names found in each crop.
The roster fixtures include REAPER, VIPER, NOMAD, GHOST, HAVOC, SABLE, ONYX and DRIFT.

## Pixel sources

Only existing photos and real UI pixels are used. No imagery is generated.
The photo inputs are `hero.jpg`, `weapon-assault_rifle.jpg`,
`weapon-shotgun.jpg` and `weapon-charge_rifle.jpg`, all under `site/photos/`.
Photos have a slow 2.5 percent zoom.
UI frames and captions stay still. Scenes use clean cuts.
The composer uses explicit frame positions, not elapsed render time.
Static UI scenes reuse the same frame bytes.

`composer.html` loads `site/assets/site.css` and the local Oswald and Chakra Petch fonts.
It uses the site's background, panel, text and accent colours. It adds no external icons.
`kit.jpg` is excluded because a product label is visible on the tagger.
The arsenal photos show software weapon choices, not extra physical taggers.
MC address text and QR images have an opaque mask. The HUD check rejects IP address text.
The video makes no field evidence claim and adds no product branding.

## Publish to the site

The landing page plays the landscape cut. The square cut is for social posts and is not on the site.

1. Render: `node site/video/build.mjs`.
2. Look at every scene. Make a contact sheet with ffmpeg, or keep the frames with `--keep-frames`.
3. Copy `highlight-16x9.mp4`, `highlight-16x9.webm`, `highlight-16x9-poster.jpg` and `highlight-16x9.json` from `site/video/out/` to `site/media/`.
   The JSON file holds the captions and the hash of each file of that render. The page gives the captions to screen readers.
   The site build fails when any of the four files comes from another render (`site/lib/highlight.mjs`).
   A build that fails after the landscape files moved leaves the old JSON in `out/`: render again, do not edit the hashes.
   Each new render adds about 2.7 MB to the git history. Publish a render only when the video changes.
4. Build the site. The `highlight` data component in `site/lib/landing.mjs` embeds the video.
   The site build hashes the media files in `site/media/` as it hashes photos. It does not deploy the JSON file.
5. For a review of the page, run `node site/video/storyboard.mjs <folder>`.
   The folder must be new, empty or an earlier storyboard. It builds the site into the folder and writes `storyboard.html` beside it: live frames of the landing page, clipped to the video.

The video is the hero of the landing page. It starts by itself, muted, and loops; a button pauses it (`site/assets/site.js`).
It does not start by itself under reduced motion or data saver. The poster is the first frame, so the start shows no jump.
Captions sit above the bottom tenth of the frame, so the native player controls do not cover them.
The build is run outside the Codex sandbox: the sandbox blocks ffmpeg and Chromium.
