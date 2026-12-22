#!/usr/bin/env bash
# Add + configure the Android platform. Safe to re-run.
#
# `android/` is git-ignored (generated, like `ios/`), so anything hand-edited in
# there is lost the next time the platform is regenerated. Every Android setting
# we depend on therefore lives HERE, in a committed script, not in the generated
# Gradle project.
#
#   npm run android:setup   # add the platform if missing, then apply our config
#
# Requires JDK 21 + the Android SDK (Capacitor 8).
#
# --- What this patches, and why ---------------------------------------------
# The BLE plugin's manifest declares a plain BLUETOOTH_SCAN + ACCESS_FINE_LOCATION.
# On Android 12+ that makes every BLE scan "location-deriving", so it returns
# ZERO results whenever the system Location toggle is off — even though we never
# use location. iOS has no such rule, which is why the app scanned fine there and
# came up empty on Android. We flag the scan `neverForLocation` (so no location is
# needed on Android 12+) and cap the legacy location perms at API 30 (they are
# only required to scan on Android 11 and below). Paired with
# `BleClient.initialize({ androidNeverForLocation: true })` in src/app.js.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d android ]; then
  echo "==> adding Android platform"
  npx cap add android
else
  echo "==> Android platform present; syncing web assets + plugins"
  npx cap sync android
fi

MANIFEST="android/app/src/main/AndroidManifest.xml"
echo "==> patching $MANIFEST (BLE-without-location)"

python3 - "$MANIFEST" <<'PY'
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()

# 1) ensure the tools: namespace on the <manifest> root (needed for tools:node)
if "xmlns:tools=" not in s:
    s = s.replace(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">',
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    xmlns:tools="http://schemas.android.com/tools">',
        1,
    )

# 2) inject our permission overrides once (idempotent via the marker comment)
MARKER = "<!-- Open BRX: BLE without location -->"
# Applied ONE PERMISSION AT A TIME, not as an all-or-nothing block. The old form was gated on MARKER
# being absent, so once a machine had an `android/` every permission added to this script afterwards
# silently never landed there: the 2026-08-30 published apk shipped without ACCESS_NETWORK_STATE,
# ACCESS_WIFI_STATE, CHANGE_NETWORK_STATE, FOREGROUND_SERVICE(_CONNECTED_DEVICE) and
# POST_NOTIFICATIONS, the very gates §8b calls not optional. Per-entry insertion heals such a tree.
ENTRIES = [
    # (a substring that proves this entry is already applied, the xml to insert)
    ('usesPermissionFlags="neverForLocation"',
     '    <uses-permission android:name="android.permission.BLUETOOTH_SCAN"\n'
     '        android:usesPermissionFlags="neverForLocation" tools:node="replace" />\n'),
    ('ACCESS_FINE_LOCATION"\n        android:maxSdkVersion="30"',
     '    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION"\n'
     '        android:maxSdkVersion="30" tools:node="replace" />\n'),
    ('ACCESS_COARSE_LOCATION"\n        android:maxSdkVersion="30"',
     '    <uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION"\n'
     '        android:maxSdkVersion="30" tools:node="replace" />\n'),
    # --- field LAN gates (net.md §8b): ws:// to a private IP + bind to the game Wi-Fi ---
    ('android.permission.ACCESS_NETWORK_STATE',
     '    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />\n'),
    ('android.permission.ACCESS_WIFI_STATE',
     '    <uses-permission android:name="android.permission.ACCESS_WIFI_STATE" />\n'),
    ('android.permission.CHANGE_NETWORK_STATE',
     '    <uses-permission android:name="android.permission.CHANGE_NETWORK_STATE" />\n'),
    # TODO node.md §3.11: the keep-alive foreground service (foregroundServiceType="connectedDevice")
    # is not built yet; keep-awake covers screen-on only
    ('android.permission.FOREGROUND_SERVICE"',
     '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />\n'),
    ('android.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE',
     '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE" />\n'),
    ('android.permission.POST_NOTIFICATIONS',
     '    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />\n'),
    # camera look-through (@capacitor-community/camera-preview) and the in-app MC QR scanner
    ('android.permission.CAMERA',
     '    <uses-permission android:name="android.permission.CAMERA" />\n'),
    # utility mode: a phone that IS a station advertises (app/plugins/brx-beacon); Android 12+ runtime permission
    ('android.permission.BLUETOOTH_ADVERTISE',
     '    <uses-permission android:name="android.permission.BLUETOOTH_ADVERTISE" />\n'),
]

# 2b) allow cleartext ws:// to the private LAN (API 28+ blocks it by default). Capacitor's
#     `allowMixedContent` is about mixed HTTPS pages, NOT this. Set it on <application>.
if 'android:usesCleartextTraffic' not in s:
    s = re.sub(r'(<application\b)', r'\1 android:usesCleartextTraffic="true"', s, count=1)

# 2d) no Android Auto Backup: it would copy the player name, the Mission Control keys and the debug
#     switch to the user's Google Drive and restore them on a reinstall (privacy.md says uninstall deletes them).
if 'android:allowBackup="false"' not in s:
    s, n = re.subn(r'android:allowBackup="[^"]*"', 'android:allowBackup="false"', s, count=1)
    if n == 0:
        s = re.sub(r'(<application\b)', r'\1 android:allowBackup="false"', s, count=1)
# Android 12+ reads dataExtractionRules instead, and allowBackup does not stop a phone-to-phone transfer:
# exclude every domain from both the cloud backup and the device transfer.
if 'android:dataExtractionRules' not in s:
    s = re.sub(r'(<application\b)', r'\1 android:dataExtractionRules="@xml/data_extraction_rules"', s, count=1)
import os
xml_dir = os.path.join(os.path.dirname(p), "res", "xml")
os.makedirs(xml_dir, exist_ok=True)
DOMAINS = "".join(f'        <exclude domain="{d}" path="." />\n' for d in ("root", "file", "database", "sharedpref", "external",
                                                                     "device_root", "device_file", "device_database", "device_sharedpref"))
with open(os.path.join(xml_dir, "data_extraction_rules.xml"), "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0" encoding="utf-8"?>\n<data-extraction-rules>\n'
            f'    <cloud-backup>\n{DOMAINS}    </cloud-backup>\n'
            f'    <device-transfer>\n{DOMAINS}    </device-transfer>\n</data-extraction-rules>\n')

# 2c) landscape-only, rail-mounted: force it on the main activity.
if 'android:screenOrientation' not in s:
    s = re.sub(r'(<activity\b)', r'\1 android:screenOrientation="landscape"', s, count=1)
if MARKER not in s:
    s = s.replace("</manifest>", f"\n    {MARKER}\n</manifest>", 1)
added = []
for probe, xml in ENTRIES:
    if probe in s:
        continue
    s = s.replace("</manifest>", xml + "</manifest>", 1)
    added.append(re.search(r'android\.permission\.([A-Z_]+)', xml).group(1))
print("   added: " + (", ".join(added) if added else "nothing (already complete)"))

open(p, "w", encoding="utf-8").write(s)
print("   ok")
PY

# --- fullscreen HUD: no status bar over the top-right corner ---------------------------------
# On device the clock / battery / signal strip covered the HUD's ⓘ button (Tony, 2026-09-04). A
# rail-mounted game HUD is fullscreen. Capacitor's generated theme is regenerated with the platform,
# so the flag lives here, not in the project. The web layer also insets by the safe area.
STYLES="android/app/src/main/res/values/styles.xml"
if [ -f "$STYLES" ] && ! grep -q 'android:windowFullscreen' "$STYLES"; then
  echo "==> styles.xml: AppTheme.NoActionBar gets android:windowFullscreen"
  python3 - "$STYLES" <<'FULLSCREEN'
import sys, re
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
m = re.search(r'(<style name="AppTheme\.NoActionBar"[^>]*>)', s)
if m:
    s = s[:m.end()] + '\n        <item name="android:windowFullscreen">true</item>' + s[m.end():]
    open(p, "w", encoding="utf-8").write(s); print("   ok")
else:
    print("   AppTheme.NoActionBar not found - add android:windowFullscreen by hand")
FULLSCREEN
fi

# --- launch splash: a plain fill of the app's own background colour, no logo (F395) ----------
# Tony's decision, sitting B follow-up 2026-09-25: "Splash just do a black screen. Background
# color of the app. Nothing fancy." (www/index.html's `html,body`/`#stage` background is #030407.)
#
# The FIRST fix here centred Capacitor's stock placeholder bitmap instead of stretching it, but
# that patched the wrong attribute: `AppTheme.NoActionBarLaunch` extends the AndroidX
# `Theme.SplashScreen` compat theme (androidx.core:core-splashscreen, `variables.gradle`), and
# that theme's actual window background comes from its own `windowSplashScreenBackground` /
# `windowSplashScreenAnimatedIcon` attrs, not from plain `android:background` -- confirmed by
# reading the library's own resources (compat_splash_screen_no_icon_background.xml always draws
# `?attr/windowSplashScreenBackground` plus a centred, size-boxed `?windowSplashScreenAnimatedIcon`;
# on API 31+ those two attrs bridge straight to the platform's native SplashScreen API instead).
# Neither path ever reads `android:background`, so that item was dead weight either way.
# Fix: set the two attrs the theme actually uses. Background = the app's own colour; icon = fully
# transparent, so nothing (not even Android's default placeholder icon) draws on top of it. Also
# colour the status/nav bars for the moment right after the splash dismisses and before the
# WebView has painted (`AppTheme.NoActionBar`, the runtime theme `BridgeActivity.onCreate` switches
# to) so neither phase flashes the platform's default white. This is regenerated with the
# platform, so it lives here, not as a hand-edit under android/.
SPLASH_BG="#030407"
if [ -f "$STYLES" ] && ! grep -q 'windowSplashScreenBackground' "$STYLES"; then
  echo "==> styles.xml: plain $SPLASH_BG launch splash, no logo, no white flash on the bars"
  python3 - "$STYLES" "$SPLASH_BG" <<'SPLASH'
import sys, re
p, bg = sys.argv[1], sys.argv[2]
s = open(p, encoding="utf-8").read()

# Two known "before" shapes: the pristine Capacitor stock template, and the intermediate F395
# fix (e51273f7) that this one supersedes -- a tree that already ran android-setup.sh once before
# this fix landed has the intermediate shape, not the stock one, and must still upgrade cleanly.
launch_variants = [
    # pristine Capacitor stock template
    '<style name="AppTheme.NoActionBarLaunch" parent="Theme.SplashScreen">\n        <item name="android:background">@drawable/splash</item>\n    </style>',
    # intermediate F395 fix (e51273f7): centred-logo drawable, superseded by this plain-colour fix
    '<style name="AppTheme.NoActionBarLaunch" parent="Theme.SplashScreen">\n        <item name="android:background">@drawable/splash_background</item>\n    </style>',
]
launch_new = (
    '<style name="AppTheme.NoActionBarLaunch" parent="Theme.SplashScreen">\n'
    f'        <item name="windowSplashScreenBackground">{bg}</item>\n'
    '        <!-- fully transparent: hides Android 12+\'s default placeholder icon too -->\n'
    '        <item name="windowSplashScreenAnimatedIcon">@android:color/transparent</item>\n'
    '    </style>'
)
for launch_old in launch_variants:
    if launch_old in s:
        s = s.replace(launch_old, launch_new, 1)
        break
else:
    print("   AppTheme.NoActionBarLaunch not found in a known shape - set windowSplashScreenBackground/windowSplashScreenAnimatedIcon by hand", file=sys.stderr)
    sys.exit(1)

m = re.search(r'(<style name="AppTheme\.NoActionBar"[^>]*>)', s)
if not m:
    print("   AppTheme.NoActionBar not found in the expected shape - set statusBarColor/navigationBarColor by hand", file=sys.stderr)
    sys.exit(1)
bars = (
    f'\n        <item name="android:statusBarColor">{bg}</item>'
    f'\n        <item name="android:navigationBarColor">{bg}</item>'
    f'\n        <item name="android:windowBackground">{bg}</item>'
)
s = s[:m.end()] + bars + s[m.end():]

open(p, "w", encoding="utf-8").write(s)
print("   ok")
SPLASH
fi

# --- fullscreen HUD, part 2: hide the system bars at runtime ---------------------------------
# Office test 2026-09-19 (Android 13/14): `android:windowFullscreen` above is ignored since API 30 --
# edge-to-edge is the platform default and the status bar drew back over the HUD's top-right corner. The
# fix on API 30+ is a runtime call, `WindowInsetsControllerCompat`, from the activity -- there is no
# manifest/theme flag for it. `MainActivity.java` is generated (git-ignored, rebuilt with the platform),
# so this patches it here rather than by hand, same as the manifest and styles.xml above.
MAINACT=$(find android/app/src/main/java -name MainActivity.java 2>/dev/null | head -1)
if [ -n "$MAINACT" ] && ! grep -q 'Open BRX: fullscreen' "$MAINACT"; then
  echo "==> patching $MAINACT (immersive fullscreen, swipe to reveal)"
  python3 - "$MAINACT" <<'IMMERSIVE'
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()

IMPORTS = (
    "import android.os.Bundle;\n"
    "import androidx.core.view.WindowCompat;\n"
    "import androidx.core.view.WindowInsetsCompat;\n"
    "import androidx.core.view.WindowInsetsControllerCompat;\n"
)
for line in IMPORTS.splitlines(keepends=True):
    if line.strip() and line not in s:
        # after the package line, before the first existing import (or the class if there is none)
        anchor = re.search(r'^package [^\n]+\n', s, re.M)
        at = anchor.end() if anchor else 0
        s = s[:at] + "\n" + line + s[at:]

METHOD = '''
    // Open BRX: fullscreen, part 2 (android-setup.sh) -- android:windowFullscreen (styles.xml) is
    // ignored on API 30+; edge-to-edge is the platform default there and the status bar drew back over
    // the HUD's top-right corner (office test 2026-09-19, Android 13/14). Immersive sticky: hidden until
    // a swipe from the edge reveals it, then it auto-hides again -- never a permanent tap target lost.
    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        WindowInsetsControllerCompat controller = WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        controller.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        controller.hide(WindowInsetsCompat.Type.systemBars());
    }
'''

if re.search(r'\bonCreate\s*\(', s):
    # Capacitor's default template has none, but do not risk a duplicate-method compile error if a
    # later template (or a prior hand edit, now lost to regeneration) ever adds one.
    # Review 2026-09-19: this used to just print and carry on, so a build could ship with no immersive
    # fullscreen patch and nothing said so -- exit non-zero instead, so `set -e` stops the script here
    # rather than reporting "done" over a half-applied setup.
    print("   MainActivity already defines onCreate - the immersive patch cannot apply automatically", file=sys.stderr)
    print("   add the immersive lines (see android-setup.sh's IMMERSIVE block) inside it by hand, then re-run", file=sys.stderr)
    sys.exit(1)
else:
    m = re.search(r'(public class MainActivity extends BridgeActivity\s*\{)', s)
    if m:
        s = s[:m.end()] + METHOD + s[m.end():]
        open(p, "w", encoding="utf-8").write(s)
        print("   ok")
    else:
        print("   MainActivity's class body not found in the expected shape - add the immersive onCreate by hand")
IMMERSIVE
fi

# --- app version: keep the APK in step with app/package.json ---------------------------------
# `npx cap add android` writes versionName "1.0" / versionCode 1. That is Capacitor's placeholder,
# not our version, and it is what a downloader sees in Settings > Apps. Stamp the real one, and
# derive a monotonic versionCode from it (scripts/app_version.py: 0.1.0 -> 100) so a later build upgrades over an older one.
echo "==> stamping app version from package.json"
python3 - android/app/build.gradle <<'VERSTAMP'
import re, sys
sys.path.insert(0, "scripts")
from app_version import build_number, version   # one formula for Android and iOS
gradle = sys.argv[1]
ver = version()
code = build_number(ver)
s = open(gradle, encoding="utf-8").read()
s = re.sub(r"versionCode\s+\d+", f"versionCode {code}", s, count=1)
s = re.sub(r'versionName\s+"[^"]*"', f'versionName "{ver}"', s, count=1)
open(gradle, "w", encoding="utf-8").write(s)
print(f"   versionName {ver} / versionCode {code}")
VERSTAMP

# --- release signing: read from OUTSIDE the repo, never generate or store a key here -----------
# `assembleRelease` with no signingConfig produces an apk that is either unsigned or (worse)
# silently signed with the debug key, which looks like a release but is not one (B21: 0.3.x was
# published debug-signed by accident). We patch in a `signingConfigs.release` that Gradle only uses
# when real signing material is present, and we make `assembleRelease`/`bundleRelease` fail with a
# clear message otherwise. Tony creates the actual keystore himself; this script never touches key
# material. See app/README.md > Release signing.
GRADLE="android/app/build.gradle"
echo "==> patching $GRADLE (release signingConfig)"
python3 - "$GRADLE" <<'SIGNING'
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()

MARKER = "// Open BRX: release signing (android-setup.sh)"
if MARKER in s:
    print("   already applied")
else:
    prelude = (
        MARKER + "\n"
        "// Signing material lives OUTSIDE the repo: never a keystore, a password or a key in git.\n"
        "// Resolved in order from environment variables, then a local properties file (in order:\n"
        "// $BRX_KEYSTORE_PROPERTIES, android/keystore.properties, ~/.brx/keystore.properties).\n"
        "// See app/README.md > Release signing.\n"
        "def brxKeystoreProps = new Properties()\n"
        "def brxKeystorePropsFile = System.getenv(\"BRX_KEYSTORE_PROPERTIES\")\n"
        "    ? file(System.getenv(\"BRX_KEYSTORE_PROPERTIES\"))\n"
        "    : (rootProject.file(\"keystore.properties\").exists()\n"
        "        ? rootProject.file(\"keystore.properties\")\n"
        "        : new File(System.getProperty(\"user.home\"), \".brx/keystore.properties\"))\n"
        "if (brxKeystorePropsFile.exists()) {\n"
        "    brxKeystorePropsFile.withInputStream { brxKeystoreProps.load(it) }\n"
        "}\n"
        "def brxStoreFile     = System.getenv(\"BRX_KEYSTORE\")          ?: brxKeystoreProps.getProperty(\"storeFile\")\n"
        "def brxStorePassword = System.getenv(\"BRX_KEYSTORE_PASSWORD\") ?: brxKeystoreProps.getProperty(\"storePassword\")\n"
        "def brxKeyAlias      = System.getenv(\"BRX_KEY_ALIAS\")         ?: brxKeystoreProps.getProperty(\"keyAlias\")\n"
        "def brxKeyPassword   = System.getenv(\"BRX_KEY_PASSWORD\")      ?: brxKeystoreProps.getProperty(\"keyPassword\")\n"
        "def brxHasReleaseSigning = brxStoreFile && brxStorePassword && brxKeyAlias && brxKeyPassword\n"
        "\n"
    )
    s = prelude + s

    # signingConfigs block, right after the `android {` opening line
    s, n = re.subn(
        r"(android \{\n)",
        r"\1    signingConfigs {\n"
        r"        if (brxHasReleaseSigning) {\n"
        r"            release {\n"
        r"                storeFile file(brxStoreFile)\n"
        r"                storePassword brxStorePassword\n"
        r"                keyAlias brxKeyAlias\n"
        r"                keyPassword brxKeyPassword\n"
        r"            }\n"
        r"        }\n"
        r"    }\n",
        s, count=1,
    )
    if n != 1:
        print("   android {} block not found in the expected shape - add signingConfigs by hand", file=sys.stderr)
        sys.exit(1)

    # buildTypes.release: never debuggable, and signed only when the material is present
    old_release = (
        "        release {\n"
        "            minifyEnabled false\n"
        "            proguardFiles getDefaultProguardFile('proguard-android.txt'), 'proguard-rules.pro'\n"
        "        }\n"
    )
    new_release = (
        "        release {\n"
        "            minifyEnabled false\n"
        "            proguardFiles getDefaultProguardFile('proguard-android.txt'), 'proguard-rules.pro'\n"
        "            debuggable false\n"
        "            if (brxHasReleaseSigning) {\n"
        "                signingConfig signingConfigs.release\n"
        "            }\n"
        "        }\n"
    )
    if old_release not in s:
        print("   buildTypes.release not found in the expected shape - add debuggable false / signingConfig by hand", file=sys.stderr)
        sys.exit(1)
    s = s.replace(old_release, new_release, 1)

    # Fail assembleRelease/bundleRelease loudly when signing is not configured, instead of quietly
    # shipping an unsigned or debug-signed "release".
    s = s.rstrip("\n") + "\n\n" + (
        "// Open BRX: refuse an unsigned or debug-signed \"release\" (android-setup.sh)\n"
        "gradle.taskGraph.whenReady { graph ->\n"
        "    def buildingRelease = graph.allTasks.any { it.name in [\"assembleRelease\", \"bundleRelease\"] }\n"
        "    if (buildingRelease && !brxHasReleaseSigning) {\n"
        "        throw new GradleException(\n"
        "            \"Release signing is not configured. Set BRX_KEYSTORE, BRX_KEYSTORE_PASSWORD, \" +\n"
        "            \"BRX_KEY_ALIAS and BRX_KEY_PASSWORD, or write storeFile/storePassword/keyAlias/keyPassword \" +\n"
        "            \"to the file BRX_KEYSTORE_PROPERTIES names, android/keystore.properties or ~/.brx/keystore.properties. See app/README.md > Release signing.\"\n"
        "        )\n"
        "    }\n"
        "}\n"
    )

    open(p, "w", encoding="utf-8").write(s)
    print("   ok")
SIGNING

echo "==> resulting BLE/location permissions:"
grep -A1 -E "BLUETOOTH_SCAN|ACCESS_(FINE|COARSE)_LOCATION" "$MANIFEST" || true
echo "==> done. Build a distributable APK with: npm run android:apk (debug) or npm run android:release (signed)"
