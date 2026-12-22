# Open BRX Laser Tag: the per-player phone app

One codebase → **Android + iOS**, one phone driving **one** BRX tagger over native BLE
([Capacitor](https://capacitorjs.com/) + [`@capacitor-community/bluetooth-le`](https://github.com/capacitor-community/bluetooth-le))
and reporting to **Mission Control** over the field Wi‑Fi. This is the *node* from
[`docs/spec/node.md`](../docs/spec/node.md) (contracts A6): the game engine, the **Phone HUD v2**
(landscape, rail-mounted), and the M‑NET wire.

The app builds `www/licences.txt` for offline reading from the diagnostics panel.

**Why native, not a web app:** iOS has no Web Bluetooth, and Android Chrome needs `chrome://flags`
that never stick. See [`../docs/adr/0001-companion-rider-architecture.md`](../docs/adr/0001-companion-rider-architecture.md).

## Shape

```
src/engine.js        DOM/BLE-free state machine (node.md §3): lifecycle, frames→facts, §3.10 resync
src/brxlink.js       the seed's hardware-proven BLE plumbing behind a thin interface
src/transport/       the M-NET client (Transport); see its README
src/hud/hud.js       the Phone HUD v2 renderer (a pure function of engine state)
src/app.js           composition: engine + brxlink + transport + hud + Capacitor plugins
src/demo.js          ?demo — a scripted fake gun + fake MC for desktop-browser development
www/index.html       the holo-theme CSS + #frame stage (design brief: docs/spec/design/phone-hud.md)
```

**Where the wire types come from:** `src/transport/contract.gen.js` is generated, not hand-kept — see
`src/transport/README.md`. It renders from `mcp/brx_mcp/mc/types.py` + `envelope.py` by
`python3 mcp/tools/gen_contract.py` (repo root), and `mcp/tests/test_contract_generated.py` fails CI
when it drifts from the source. Never hand-edit `contract.gen.js`; `envelope.js` imports its tables
and re-exports them under the names it already exported.

## Supported phones

**Android 7.0+ (`minSdk` 24) with Android System WebView 111+.** **iOS 16.2+.**

Android System WebView updates from the Play Store on its own, separately from the Android OS
version — it is not tied to an OS release the way Safari is tied to an iOS release. A phone on
Android 7 (2016) can still be running a current WebView as long as Google still serves it updates and
the owner has ever let the Play Store update apps, so `minSdk` 24 and a WebView floor of 111 are not a
contradiction: the OS floor is about API availability, the WebView floor is about what ships inside
that WebView, and the two update on entirely different schedules.

The WebView floor is enforced by Capacitor itself, not by app code: `capacitor.config.json` sets
`android.minWebViewVersion` to 111, so `Bridge.isMinimumWebViewInstalled()` redirects a WebView below
it to `server.errorPath` (`www/webview-too-old.html`, a plain static page with an UPDATE WEBVIEW
button) before `index.html`/`app.js` ever load. `scripts/build.mjs`'s esbuild `target` is kept at the
same `chrome111` so the bundle never ships syntax that floor cannot parse.

111, not Capacitor's own documented minimum of 60 and not the 87 this first raised to (2026-09-24),
because two rounds of field testing on a factory Pixel 5 (Android 11, WebView 83) found the CSS needs
it, twice over:
- The `inset` shorthand (`position:absolute;inset:0`) for every full-bleed HUD overlay layer — Chrome
  87 / Safari 14.1. Below it the declaration is invalid, the layer keeps its static position, and the
  HUD renders "shifted left and off screen" instead of covering the frame. Flexbox `gap` (~116 rules,
  Chrome 84) is the same class of bug at a lower version.
- `color-mix()` (Chrome 111 / Safari 16.2, ~33 uses) — not cosmetic, as first assessed: 17 uses are a
  `background` with no fallback colour, and several of those ARE a meter's fill (the `.reloading`/
  `.switching`/`.down .near` progress bars). Below 111 the whole `background` declaration is invalid,
  so the fill is not a worse colour, it is gone — no reload/weapon-switch/spawn-protection countdown
  at all, a silent loss of information mid-match, not just a look.

Nothing else in the CSS or in this app's own JS needs more than 111 to lay out, inform or run
correctly (re-audited at this floor: `:has()`, Chrome 105, three purely presentational rules — a
chip-bar position, a hidden pill, a countdown offset — now sits BELOW the floor). The JS runtime APIs
this app calls that landed after Chrome 60 (`globalThis` 71, `Object.fromEntries` 73,
`Promise.prototype.finally` 63) are all comfortably below 111 too, so there is no polyfill file.

**iOS 16.2**, because `color-mix()` needs Safari 16.2 — one version above Capacitor 8's own default
deployment target (15.0), which is why `scripts/ios-setup.sh` now raises `IPHONEOS_DEPLOYMENT_TARGET`
(`ios/App/App.xcodeproj/project.pbxproj`) and `CapApp-SPM/Package.swift`'s `platforms` to 16.2 itself:
nothing in Capacitor's own CLI does it for us (it only ever reads that value back, never writes it).

## Run it

```bash
npm ci && npm run build                 # bundle src/app.js -> www/app.js (esbuild)
# desktop browser, no hardware, no server: open www/index.html?demo (scripted match)
python3 -m http.server -d www 8080      # then http://localhost:8080/?demo
```

Against a **real Mission Control** (see `mcp/brx_mcp/mc`): from the `app/` directory run `../.venv/bin/python -m brx_mcp.mc --demo`, note the
`ws://<ip>:8766/ws` it prints, connect a gun in the app, then type/scan that address on the CONNECTED
screen. The MC screen also shows a QR of the same URL. The Python reference node is
`mcp/brx_mcp/mc/mock_node.py`; a real `FrameBundle` to develop against is
`mcp/brx_mcp/mc/golden_bundle.json`.

## Tests

```bash
npx playwright install chromium           # once; npm test includes focused screen truth
npm test                                  # all unit tests + A38 standby UI at both phone sizes
node --test test/engine.test.mjs        # engine (node.md §3, A6)
node --test test/transport.test.mjs     # the wire (needs ../.venv for the integration test)
                                         #   (run the two files separately — each spins up a server, so a
                                         #    single `node --test test/` can clash on resources)
node --test test/beacon.test.mjs        # the utility-item advert codec + presence
npm run ui:screens                      # screen truth: what a person sees, per state (tools/README.md)
npm run typecheck:null                  # strict-null check of src/ against null-baseline.json (the app-null job)
```

**The strict-null gate** (bench 2026-11-14: a null `bindAt` broke every revive in 0.4.41). `tools/null-gate.mjs` runs
`tsc` with `strictNullChecks` over `src/` and counts the errors per file, code and message. A count above
`null-baseline.json` fails. Fix a new error; do not add it to the baseline. After you fix old errors, run
`node tools/null-gate.mjs --update` and commit the smaller baseline.

**Reviewing or changing a screen?** Start `npm run ui:stage`, jump to the state, and add a `screens.mjs` step
that fails before the fix (see `docs/hud-review-2026-09-03.md` for how the last review was run).

## Field-LAN gates ([`docs/spec/contracts.md` §5c](../docs/spec/contracts.md#5c-platform-network-gates-blocking-live-in-appscripts-setupsh--preflight))

`scripts/ios-setup.sh` / `scripts/android-setup.sh` apply the settings the LAN path needs and that a
regenerated platform would wipe: iOS Local-Network + Bonjour + ATS local networking + `bluetooth-central`
background mode + landscape; Android cleartext + Wi‑Fi/network-state + foreground-service + landscape.
The BLE-without-location fix is there too. **These are not optional** — without them `ws://` to a
private IP silently never opens, or a BLE scan returns nothing.
Android 11 and older (API 30 and lower) are different: there a BLE scan finds nothing while the system
Location toggle is off, whatever the manifest says. The picker checks this (`src/location.js`, F340) and shows
TURN ON LOCATION TO FIND YOUR TAGGER with a button to the Location settings. Android 12+ and iOS skip the check.

## Prerequisites

**Everyone:** [Node.js](https://nodejs.org/) 22.12+ (`brew install node`, or nvm). That's all you need
to build the web bundle.

**To build for iOS** — macOS only:
- **Full Xcode** from the App Store. Command Line Tools alone are *not* enough — `xcodebuild`
  will refuse with *"requires Xcode, but active developer directory is a command line tools
  instance"*. Xcode is a ~15 GB install.
- An Apple ID for signing. A **free** one works and gives 7-day on-device builds, which is fine for
  testing; only App Store distribution needs the paid developer account.
- **CocoaPods is NOT required.** Capacitor 8 wires plugins through Swift Package Manager
  (`ios/App/CapApp-SPM/Package.swift`). Older Capacitor guides telling you to `pod install` do not
  apply here.

**To build for Android:**
- **JDK 21** (Capacitor 8 requires it) and the Android SDK — easiest via
  [Android Studio](https://developer.android.com/studio).

## Commands

```bash
npm ci                  # install exactly what the lockfile pins
npm run build           # bundle src/app.js -> www/app.js  (scripts/build.mjs, esbuild)

npm run ios:setup       # build, add the iOS platform if missing, apply our iOS config
npm run ios:open        # open the project in Xcode  (needs full Xcode)
npm run ios:push        # build + install + launch on every paired iPhone, over Wi-Fi (see below)

npm run android:setup   # build, add the Android platform if missing, sync
npm run android:apk     # build a DEBUG APK (-> webapp/download/); APK_PUBLISH=0 to build only, see below
npm run android:release # build a SIGNED release APK; fails clearly with no key (see Release signing)
npm run android:install # build from the working tree, install on the attached phone over adb, launch (bench loop)
npm run sync            # build + sync every platform already added

npm run ui:stage        # the STAGE harness: the real HUD + the utility screen in a phone frame, every state,
                        #   an event panel (fire / hit / death / respawn / reload / switch / kill / alerts…) → http://localhost:4190/
npm run ui:screens      # the screen-truth suite (tools/screens.mjs): every reviewed screen state at two widths
npm run ui:moments      # the transient-moment suite; `node tools/e2e.mjs` = the full browser suite against a real MC
```

### The build version the phone reports

`npm run build` is `scripts/build.mjs`, and it BAKES the build identity into the bundle:
`__APP_VER__` becomes `"<package.json version>+<git short sha>[-dirty]"` (`0.1.8+28c9e76-dirty`), read
by `src/build.js` and sent on `hello` and on **every** `status` heartbeat alongside
`platform` (`android`/`ios`/`web`, from Capacitor's own platform API). Contracts A29: the app used to
report a hard-coded `hud-0.2`, so Mission Control could not tell a fortnight-old APK from the tree in
front of you — and the muster version rollup, the APP-MAJOR readiness blocker and the "older than the
release" amber all need a real number. Everything that ships the app runs `npm run build` first
(`sync`, `ios:setup`, `android:setup`, `android:apk`, `ui:stage`, `ui:screens`), so everything bakes
it. The dirty flag counts TRACKED changes only, and a checkout with no git reads `<version>+unknown`.
The first two rows of the debug panel's LINK section show what this phone is actually running.

### Getting a build onto an iPhone

`npm run ios:push` is the iOS equivalent of sideloading an APK: it bundles `src/`, re-applies
`ios-setup.sh`, then builds, installs and launches on **every paired iPhone** — over the local
network, no cable. `-- --list` shows the targets without building, `-- <text>` filters by name or
UDID, `-- --no-launch` leaves the app closed. Like `android:apk`, it bakes in the **working tree**
and warns about anything uncommitted; it prints the short SHA it built from, so a phone can always
be traced back to a tree.

The phone must be on the same Wi-Fi, awake, paired, with **Developer Mode** on
(*Settings > Privacy & Security*) and this Mac's certificate trusted
(*Settings > General > VPN & Device Management*). The script names whichever of those is missing
rather than leaving you with xcodebuild's *"Timed out waiting for all destinations"*.

⚠ This is a **development** install signed with the project's `DEVELOPMENT_TEAM`. On a free Apple ID
the app stops launching after **7 days** — re-run to refresh. TestFlight is a separate path and
this script never uploads anything.

### Publishing the Android build

The release process — bump the version, build the signed APK, verify it, publish the GitHub Release,
update the site's sidecar — is [`RELEASING.md`](RELEASING.md). Follow that for any build meant for a
player; it also covers the `webapp/download/` sidecar contract and the private-repo release caveat.

`npm run android:apk` is a **debug** build, not the release path: it finds a JDK 21, re-applies
`android-setup.sh`, and copies the APK to `../webapp/download/brx-companion-<version>-android-debug.apk`
(git-ignored). It **publishes the APK as a GitHub Release asset** by default (tag `app-v<version>`);
set `APK_PUBLISH=0` to skip that, or `APK_OUT_DIR=<dir>` to write the APK elsewhere without touching
`webapp/download/`. It bakes in the **working tree, not the last commit**, and prints a WARNING listing
every uncommitted `app/` file it just baked in.

A debug APK sideloads fine, but a release-signed build will **not** upgrade over it (different signing
key), and it is `android:debuggable="true"`. It is signed with `~/.android/debug.keystore` — a key
unique to whichever machine built it, so two people building the same commit get different bytes.

**Version:** `android-setup.sh` stamps `versionName` from `package.json` and derives `versionCode`
from it (`0.1.0` -> `100`). Bump `package.json` before cutting a build, or every build claims to be
the same version. Capacitor's own placeholder is `1.0` / `1`, which is why this is stamped.

### Release signing

`npm run android:release` runs Gradle's `assembleRelease` instead of `assembleDebug`. It shares
`android-setup.sh` with the debug path (same version stamp, same manifest patches), so the two
builds never drift apart. It never publishes anything; that stays a separate, deliberate step. Like the
debug path, it copies the APK into `webapp/download/` and writes the `build.json` sidecar there, through
the one shared writer (`scripts/apk-sidecar.mjs`); `APK_OUT_DIR` sends a dry run elsewhere.

The cut itself (rebuild, fingerprint check, what every tester does, what to do when an install fails) is
[`RELEASING.md`](RELEASING.md); the notes of releases not yet published are in [`release-notes/`](release-notes/); a published release keeps its notes on GitHub.

**The key never lives in this repo.** `android-setup.sh` patches the generated
`android/app/build.gradle` with a `signingConfigs.release` block that reads four values, in order,
from environment variables, then from a properties file:

| Value | Env var | Properties key |
|---|---|---|
| Keystore file (absolute path) | `BRX_KEYSTORE` | `storeFile` |
| Keystore password | `BRX_KEYSTORE_PASSWORD` | `storePassword` |
| Key alias | `BRX_KEY_ALIAS` | `keyAlias` |
| Key password | `BRX_KEY_PASSWORD` | `keyPassword` |

The properties file is read from `$BRX_KEYSTORE_PROPERTIES` if set, else `android/keystore.properties`
(git-ignored, since the whole `android/` directory is), else `~/.brx/keystore.properties`. Put
`storeFile` as an **absolute path outside the repo**, for example `~/.brx/openbrx-release.jks`.

With none of these present, `assembleRelease` **fails** with a clear message naming what is
missing. It never falls back to an unsigned or debug-signed apk that looks like a release build.
`debuggable false` is also set on the release build type, always.

**One version per release.** `versionCode` comes from `package.json`'s semver (`android-setup.sh`), so a
second release at the same version could not install as an upgrade. `android:release` therefore refuses
to build when the tag `app-v<version>` already exists on `origin`: bump `"version"` first. It only reads
the remote tags, and warns rather than stops when `origin` cannot be reached.

**One-time setup, on the maintainer's machine only:**

```bash
mkdir -p ~/.brx
keytool -genkeypair -v \
  -keystore ~/.brx/openbrx-release.jks \
  -alias openbrx \
  -keyalg RSA -keysize 4096 \
  -validity 10000
```

Then either export the four env vars before `npm run android:release`, or write them once to
`~/.brx/keystore.properties`:

```properties
storeFile=/absolute/path/to/.brx/openbrx-release.jks
storePassword=<the keystore password>
keyAlias=openbrx
keyPassword=<the key password>
```

**Back up the keystore file and its passwords somewhere durable** (a password manager plus an
offline copy). Losing the key is not recoverable: Android refuses to install an update signed with
a different key over an app already on a phone, so a lost key means every future release needs a
fresh package id and every player reinstalling from scratch, not upgrading.

**The 0.3.x/0.4.x uninstall.** Every build published before this exists was signed with the
machine-local Android debug key, not this one. The first release-signed build cannot upgrade over
those installs (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`); every player uninstalls the old app once,
then installs the new signed one. After that, updates install in place as normal.

**Requirements:** JDK 21 (Capacitor 8 refuses 17 with *"invalid source release: 21"*) and the
Android SDK. `minSdk` is **24 (Android 7.0)**; `targetSdk` is 36 (both live in the generated
`android/variables.gradle`, so check them there after a Capacitor bump rather than trusting this
line). Gradle finds the SDK through `android/local.properties`, which is generated and git-ignored:
on a fresh clone export `ANDROID_HOME=~/Android/Sdk` (or wherever yours is) before the first build,
or gradle stops with *"SDK location not found"*.

### Running on a real iPhone

Xcode's own error messages don't explain most of these, so in order:

1. **Xcode ▸ Settings ▸ Accounts** → **+** → add your Apple ID.
2. Select the **App** *target* (under TARGETS — the blue project row above it has no signing
   editor), **Signing & Capabilities** → tick **Automatically manage signing** → pick your team.
   *"Signing for App requires a development team"* persists until you explicitly choose it.
3. If the **bundle identifier** is rejected as unavailable, change `appId` in
   `capacitor.config.json` and re-run `npm run ios:setup` — free accounts need a globally unique
   id, and editing it in Xcode alone is wiped when the platform regenerates.
4. **macOS asks for a keychain password** during signing. It wants your **Mac login password**
   (not your Apple ID) — `codesign` is reading the private key Xcode just created. Choose
   **Always Allow** or it re-prompts on every build.
5. **iOS 16+ needs Developer Mode**, or the install fails with *"Developer Mode disabled"*. On the
   phone: **Settings ▸ Privacy & Security ▸ Developer Mode** → on → restart → confirm after reboot.
   The item only appears once an install has been attempted.
6. **First launch fails as an untrusted developer.** On the phone:
   **Settings ▸ General ▸ VPN & Device Management** → your Apple ID → **Trust**. Then Run again.

With a free Apple ID the build **expires after 7 days**. Re-run it from Xcode, or with
`npm run ios:push` (*Getting a build onto an iPhone*, above), which needs no cable once the
phone has been paired once.

## What's generated vs. committed

Committed: `src/`, `www/index.html`, `scripts/`, `package.json`, `package-lock.json`,
`capacitor.config.json`.

**Generated and git-ignored:** `node_modules/`, `android/`, `ios/`, and **`www/app.js`**. All of it
is rebuilt by the commands above — never hand-edit anything in `ios/` or `android/` expecting it to
last, because regenerating the platform wipes it.

That last point is why **`scripts/ios-setup.sh` exists**: iOS settings we depend on have to live in
a committed script rather than in the Xcode project. It applies the Bluetooth and camera usage strings,
local-network/Bonjour and ATS exceptions, background Bluetooth mode, export-compliance declaration,
fullscreen and landscape settings, and through `scripts/ios-project.py` the version, the build number and the
privacy manifest (`scripts/ios/PrivacyInfo.xcprivacy`) that App Store Connect needs. These are not optional — **iOS terminates an app that touches
CoreBluetooth or the camera without the corresponding usage string**, and the crash gives no hint why.

## Notes

- `npm ci` prints a warning that **esbuild's install script was skipped** (npm 11+ blocks install
  scripts by default). It is harmless — the platform package ships the binary and the build works.
  Verified from a clean `npm ci`.
- **WebView debugging is a switch on the phone (B21).** The ⓘ diagnostics panel's DEVELOPER row turns
  WebView debugging (chrome://inspect on Android, Safari ▸ Develop on iOS) on or off. `plugins/brx-debug`
  stores the choice and applies it when the app starts, so it holds across restarts and in the release
  build: Android through `WebView.setWebContentsDebuggingEnabled`, iOS through WKWebView's `isInspectable`
  (`BrxDebugPlugin.java` / `BrxDebugPlugin.swift`). The default, before a player flips it, is one key for both
  platforms: `plugins.BrxDebug.defaultOn` in `capacitor.config.json`. It is ON for tester cuts; a public release sets it
  to false (`RELEASING.md`, *Public release*). `isInspectable` needs iOS 16.4; below that (or on any build where the
  native call fails) the panel shows the switch as UNSUPPORTED rather than ON/OFF or an error. The iOS
  plugin is written but not yet built with Xcode — the `iphone-build` skill exercises it on the MacBook.
- **iOS deployment target is 16.2** (`scripts/ios-setup.sh` writes it), so an iPhone X (which tops out at iOS 16.7) is supported.
- The app's arm sequence in `src/app.js` mirrors `mcp/brx_mcp/gameconfig.py`. If you change the
  protocol frames, change both — the Python side is the reference implementation and has the tests.
- **Never let a Capacitor plugin proxy be a promise's resolution value.** Plugin objects are proxies with
  a fake `then`, so `await somethingThatResolvesWith(Plugin)` calls `proxy.then()` and never settles. One
  such line hung the whole boot on device and web (keep-awake, app-state listener, auto-scan, camera and
  demo mode all silently dead) on 2026-08-26. Box the plugin (`{v: Plugin}`) instead. The `?demo` page
  reaching phase `connected` is the regression canary.
