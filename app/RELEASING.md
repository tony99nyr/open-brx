# Releasing the app

The steps for cutting a release-signed APK, then the Google Play and Apple store builds. `<version>` below is `app/package.json`'s `version`; its
notes are `release-notes/app-v<version>.md`, written to be pasted as the GitHub release body.

## Release cut checklist

Tony gives the go; nothing below publishes until then.

## Before the go

1. Wait for the last feature for this cut to land on `main`.
2. For a dry run, set `APK_OUT_DIR` (`APK_OUT_DIR=/tmp/apk-dry npm run android:release`): the build writes
   the APK and `build.json` there instead of `webapp/download/`, which the site reads. A dry run from an
   uncommitted tree stamps `<version>+<sha>-dirty`, so the APK you publish must come from step 5.
3. Check the signature. Print the fingerprint only; never the keystore, its password or its properties file:
   `apksigner verify --print-certs app/android/app/build/outputs/apk/release/app-release.apk`
   - Release key: `16d3f5ab…0697e4`. The debug key is `691cb028…b76a7f`. The release APK must show the first.
   - `aapt2 dump badging` must show `versionName='<version>'`, `versionCode='<version-code>'` (`android-setup.sh`
     derives `<version-code>` from `<version>`'s semver, e.g. `0.4.14` → `414`).

WebView debugging ships ON for tester cuts. For a public release (a store build, or a GitHub build meant
for players), follow *Public release* below first.

## On the go (Tony)

4. On a tree rebased onto `origin/main`, commit the version bump, `RELEASING.md` and the release notes. **Do not push
   yet:** the bump alone fails `test_published_build` on CI (the site still names the old version), so it goes up with
   the sidecar in step 7, in one push (0.4.14 pushed early and sent a red run).
5. Run `cd app && npm run android:release`. It builds the signed APK, copies it to `webapp/download/` as
   `brx-companion-<version>-android-release.apk` and writes `webapp/download/build.json` for it (`variant`
   "release", its bytes and sha256, the commit it built from, the `app-v<version>` asset URL). It publishes
   nothing. It first refuses an `app/node_modules` that does not match `package-lock.json` (`scripts/lock-check.mjs`):
   run `npm ci` in `app/` and build again. A release tree needs its own `node_modules`, not a link to another checkout. Repeat step 3 on this APK; the stamp must read `<version>+<sha>` with no `-dirty`, and the
   sidecar must say `"dirty": false`.
6. Install it on one bench Pixel, following the tester steps below, and bind it to a Mission Control from `main`.
7. Commit `webapp/download/build.json` on top, then push, then **publish at once**: the release `app-v<version>`
   with `webapp/download/brx-companion-<version>-android-release.apk` and `release-notes/app-v<version>.md` as its
   body. Until the release exists, the download page's link 404s. Once the release exists, its body is the record:
   delete `release-notes/app-v<version>.md` in a later commit.

## Every tester coming from 0.4.5 or earlier, once

Builds before 0.4.6 were signed with a test key, and Android refuses an update across different keys.
From 0.4.6 on, a new release installs over the old one.

1. **Uninstall** "Open BRX" ("BRX Companion" up to 0.4.50) (long-press the icon, then Uninstall). Uninstalling clears the app's saved
   settings, so the player rejoins the game Wi-Fi's Mission Control once, which is the normal join.
2. Install `app-v<version>` from the releases page. Allow "install unknown apps" for the browser if Android asks.
3. Open it once and grant Bluetooth and Nearby devices when asked.

## If install fails

- **"App not installed" or "conflicts with an existing package"**: the old build is still there, perhaps
  under a work profile or a second user. Uninstall it there too, then install again.
- **"Package appears to be invalid"**: the download is incomplete. Download it again.
- **Blocked by Play Protect**: tap "More details", then "Install anyway". This is a sideloaded build.
- **Still failing**: collect `adb logcat | grep -i PackageManager` from a bench laptop and send it to Tony.
  Do not ask the player to change anything else on the phone.

## Public release

One step: set `plugins.BrxDebug.defaultOn` to `false` in `app/capacitor.config.json`, and commit it with the version
bump. Both platforms read that key (`plugins/brx-debug`), so a new install starts with WebView debugging off. A player
can still turn it on in the ⓘ panel, and a stored choice from an earlier install still wins. Nothing else in the app
config turns debugging on: Capacitor makes only a debuggable (debug) APK inspectable. Set it back to `true` for the
next tester cut.

## Google Play

Play takes an Android App Bundle (AAB), not an APK. Build it from the same committed bump as the APK:

```bash
cd app && npm run android:bundle
```

It signs with the same release key as the APK (the upload key, in Play's words) and writes
`app/build/play/brx-companion-<version>-android-release.aab` and `app/build/play/play.json` (version, `versionCode`,
`minSdk`, `targetSdk`, bytes, sha256, commit, dirty). `AAB_OUT_DIR` sends it elsewhere. It never touches
`webapp/download/` and it uploads nothing. It skips the GitHub tag check of the APK build, because Play Console itself
refuses a `versionCode` it already has. Check the signer as in step 3, with
`keytool -printcert -jarfile <the .aab>`: it must show the release key.

Upload it by hand in Play Console (the track Tony picks: internal, closed or production). Before the first upload:

- **Play App Signing key.** Play signs what it installs with its own app signing key. To let a Play install and a
  GitHub APK upgrade over each other, enrol with *Use my own key* and export the release key with Play's PEPK tool.
  With a Google-generated key, a player must uninstall the GitHub build before installing from Play. This choice is
  permanent for the package.
- **targetSdk.** Play's floor for new apps and updates is API 36 from 31 August 2026. The build reads `targetSdk`
  from the generated `android/variables.gradle`; `play.json` records it. Check it after a Capacitor bump.
- **Public release** above.

## Apple (TestFlight, then the App Store)

On the MacBook, with full Xcode and the paid Apple Developer Program team selected in the App target:

1. `cd app && npm ci && npm run ios:setup`. `scripts/ios-setup.sh` sets every store setting: the usage strings,
   `ITSAppUsesNonExemptEncryption`, the privacy manifest (`scripts/ios/PrivacyInfo.xcprivacy`) and the version.
   The version is `package.json`'s; the build number is the Android `versionCode` (`scripts/app_version.py`).
   App Store Connect refuses a build number it already has, so a second upload of one version needs a version bump.
2. In Xcode: *Product > Archive*, then *Distribute App > App Store Connect > Upload*. This uploads to TestFlight
   only; nothing reaches the App Store until a person submits it for review in App Store Connect.
3. The first build for external testers goes through Beta App Review. Internal testers (up to 100 team members) need
   no review.
