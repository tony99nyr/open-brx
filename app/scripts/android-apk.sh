#!/usr/bin/env bash
# Build the distributable Android APK and drop it into webapp/download/ for the public site.
#
#   npm run android:apk
#
# What it does: bundle the web app, re-apply every Android setting we depend on
# (scripts/android-setup.sh — `android/` is generated and git-ignored, so those patches must be
# re-applied on every machine), build a DEBUG apk, and copy it to
# `webapp/download/brx-companion-<version>-android-debug.apk`, replacing any older apk there.
#
# It bakes in the WORKING TREE, not the last commit, and warns loudly if app/ has uncommitted
# changes. It then PUBLISHES a public GitHub Release (tag `app-v<version>`) via `gh release
# create`/`gh release upload`, and rewrites the release's asset URL into the `webapp/download/
# build.json` sidecar the site reads. Set `APK_PUBLISH=0` to skip the release step (local build
# only); `APK_OUT_DIR` overrides the output directory for a trial build that must not touch the
# site (a non-default `APK_OUT_DIR` also skips publishing). Never fatal: no `gh`, no auth, or no
# network still leaves a complete local build and a valid sidecar.
#
# This is the DEBUG path, signed with the throwaway Android debug key. The release-signed build is
# `npm run android:release` (app/README.md, Release signing); a release build does NOT upgrade over a debug one, so
# players uninstall once when they move between the two.
#
# Requires JDK 21 (Capacitor 8) and the Android SDK. If JAVA_HOME is unset or points at an
# older JDK, this script looks for a 21 in ~/.jdks and /usr/lib/jvm.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$(cd .. && pwd)"

# --- JDK 21 ------------------------------------------------------------------------------------
jdk_major() { [ -x "$1/bin/javac" ] && "$1/bin/javac" -version 2>&1 | sed -n 's/^javac \([0-9]*\).*/\1/p'; }
# macOS ships `shasum`, not `sha256sum` (the match-day machine is a MacBook)
sha256_of() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d" " -f1; else shasum -a 256 "$1" | cut -d" " -f1; fi; }
if [ -z "${JAVA_HOME:-}" ] || [ "$(jdk_major "$JAVA_HOME")" != "21" ]; then
  found=""
  # macOS keeps JDKs where java_home knows about them; Linux in ~/.jdks or /usr/lib/jvm
  if [ -x /usr/libexec/java_home ]; then
    mac="$(/usr/libexec/java_home -v 21 2>/dev/null || true)"
    [ -n "$mac" ] && [ "$(jdk_major "$mac")" = "21" ] && found="$mac"
  fi
  for c in "$HOME"/.jdks/*21* /usr/lib/jvm/*21* /usr/lib/jvm/java-21-*; do
    [ -n "$found" ] && break
    [ -d "$c" ] || continue
    if [ "$(jdk_major "$c")" = "21" ]; then found="$c"; break; fi
  done
  if [ -z "$found" ]; then
    echo "error: JDK 21 not found (Capacitor 8 needs it; javac in PATH is $(javac -version 2>&1))." >&2
    echo "       Install one (apt install openjdk-21-jdk / brew install openjdk@21, or Android" >&2
    echo "       Studio's bundled JBR) or point JAVA_HOME at it." >&2
    exit 1
  fi
  export JAVA_HOME="$found"
fi
echo "==> JDK: $JAVA_HOME ($("$JAVA_HOME/bin/javac" -version 2>&1))"

# --- build -------------------------------------------------------------------------------------
./scripts/android-setup.sh          # bundles nothing; adds/syncs the platform + our patches
npm run build                       # src/app.js -> www/app.js
npx cap copy android                # push the fresh bundle into the platform
(cd android && ./gradlew assembleDebug)

# --- publish into the site --------------------------------------------------------------------
APK="android/app/build/outputs/apk/debug/app-debug.apk"
[ -f "$APK" ] || { echo "error: $APK missing after a successful build" >&2; exit 1; }
VERSION="$(node -p "require('./package.json').version")"
# What goes in the apk is the WORKING TREE, not the last commit: npm run build bundles src/ as it is
# right now. Publishing someone's half-finished edit is silent and unrecoverable-looking, so say it.
GIT_SHA="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)"
# `|| true`: without it, `set -e` kills the run here (exit 128, no output) on a tarball checkout or
# a machine without git — after the whole gradle build, one line before the apk would be copied.
# Pathspec is all of app/ except docs: android-setup.sh writes the manifest that ships in the apk.
DIRTY="$(git -C "$REPO" status --porcelain -- app ':(exclude)app/*.md' 2>/dev/null || true)"
if [ -n "$DIRTY" ]; then
  echo
  echo "WARNING: app sources are not committed; this apk bakes in the working tree:" >&2
  echo "$DIRTY" | sed 's/^/         /' >&2
  echo "         Commit (or stash) before publishing, or the site serves an unreviewed build." >&2
  echo
fi
OUT="${APK_OUT_DIR:-$REPO/webapp/download}"   # override for a trial build that must not touch the site
# The copy, the one-APK prune and the sidecar are `scripts/apk-sidecar.mjs`, shared with android:release.
NAME="$(node scripts/apk-sidecar.mjs write --apk "$APK" --out "$OUT" --version "$VERSION" --variant debug \
  --git "$GIT_SHA" --dirty "$([ -n "$DIRTY" ] && echo 1 || echo 0)" --gradle "$REPO/app/android/variables.gradle")"
[ -n "$NAME" ] || { echo "error: apk-sidecar.mjs wrote no file name" >&2; exit 1; }

# Publish the build as a GitHub Release asset and record its URL in the sidecar. The release, not the
# repo, is where a build is meant to live: a committed apk adds ~5 MB to git history that no purge
# short of a rewrite ever gets back, and the download page reads its href from the sidecar either way.
# Never fatal: no gh, no auth, or no network still leaves a complete local build and a valid sidecar.
if [ "${APK_PUBLISH:-1}" = "1" ] && [ "$OUT" = "$REPO/webapp/download" ]; then
  TAG="app-v${VERSION}"
  if command -v gh >/dev/null 2>&1; then
    if gh release view "$TAG" >/dev/null 2>&1; then
      gh release upload "$TAG" "$OUT/$NAME" --clobber >/dev/null 2>&1 \
        && echo "    release: uploaded to existing $TAG" \
        || echo "    WARNING: could not upload to $TAG; the sidecar keeps its previous url" >&2
    else
      gh release create "$TAG" "$OUT/$NAME" --title "Open BRX phone app ${VERSION} (Android ${VARIANT:-debug})" \
        --notes "Android build of Open BRX Laser Tag, the per-player phone app. Built from ${GIT_SHA}." >/dev/null 2>&1 \
        && echo "    release: created $TAG" \
        || echo "    WARNING: could not create release $TAG; the sidecar keeps its previous url" >&2
    fi
    ASSET_URL="$(gh release view "$TAG" --json assets -q ".assets[] | select(.name==\"$NAME\") | .url" 2>/dev/null || true)"
    if [ -n "$ASSET_URL" ]; then
      node scripts/apk-sidecar.mjs set-url --out "$OUT" --url "$ASSET_URL" --release "$TAG"
      echo "    url:     $ASSET_URL"
    fi
  else
    echo "    WARNING: gh not found, so this build was not published to Releases" >&2
  fi
fi

echo
echo "==> $OUT/$NAME"
echo "    $(du -h "$OUT/$NAME" | cut -f1)  sha256 $(sha256_of "$OUT/$NAME" | cut -c1-16)…"
echo "    Next: (cd site && npm run build && npm test), then commit webapp/ and push (a push to main deploys)."
echo "    The apk itself belongs in the Release, not in git: see app/README.md."
