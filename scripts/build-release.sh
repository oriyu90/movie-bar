#!/usr/bin/env bash
# Builds a distributable MovieBar.app + DMG (design doc §22.4 Phase 5, §21).
#
# Steps: PyInstaller x2 (Coordinator LaunchAgent helper + moviebarctl CLI),
# `swift build -c release` for the GUI, assemble the .app bundle, codesign,
# then package a DMG. Apple notarization is NOT run here — design doc §25
# item 6 defers it; this produces an ad-hoc-signed build by default.
#
# Usage:
#   scripts/build-release.sh
#   CODESIGN_IDENTITY="Developer ID Application: Yuki Orita (TEAMID)" scripts/build-release.sh
set -euo pipefail

VERSION="1.0.0"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$REPO_ROOT/.build/release-app"
APP_NAME="MovieBar.app"
APP_PATH="$BUILD_DIR/$APP_NAME"
DMG_NAME="MovieBar-${VERSION}.dmg"
CODESIGN_IDENTITY="${CODESIGN_IDENTITY:--}"  # "-" = ad-hoc (design doc §25 item 6)

cd "$REPO_ROOT"

echo "== 1/6: verify version sync (design doc §22.6) =="
PY_VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' Coordinator/moviebar/__init__.py)"
PLIST_VERSION="$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" Packaging/Info.plist)"
if [[ "$PY_VERSION" != "$VERSION" || "$PLIST_VERSION" != "$VERSION" ]]; then
    echo "error: version mismatch — script VERSION=$VERSION, __init__.py=$PY_VERSION, Info.plist=$PLIST_VERSION" >&2
    echo "run scripts/bump-version.sh first, or edit VERSION= above to match." >&2
    exit 1
fi

echo "== 2/6: PyInstaller — Coordinator LaunchAgent helper =="
cd "$REPO_ROOT/Coordinator"
if [[ ! -d .venv ]]; then uv venv --python 3.12 .venv; fi
uv pip install --python .venv/bin/python -e . pyinstaller
.venv/bin/pyinstaller --noconfirm --clean --onedir \
    --name moviebar-coordinator \
    --distpath "$BUILD_DIR/pyinstaller-dist" \
    --workpath "$BUILD_DIR/pyinstaller-work" \
    -p . \
    moviebar/main.py

echo "== 3/6: PyInstaller — moviebarctl CLI =="
.venv/bin/pyinstaller --noconfirm --clean --onefile \
    --name moviebarctl \
    --distpath "$BUILD_DIR/pyinstaller-dist" \
    --workpath "$BUILD_DIR/pyinstaller-work" \
    -p . \
    moviebar/cli.py
cd "$REPO_ROOT"

echo "== 4/6: swift build -c release =="
swift build -c release

echo "== 5/6: assemble $APP_NAME =="
rm -rf "$APP_PATH"
mkdir -p "$APP_PATH/Contents/MacOS" "$APP_PATH/Contents/Resources" "$APP_PATH/Contents/Library/LaunchAgents"

cp .build/release/MovieBar "$APP_PATH/Contents/MacOS/MovieBar"
cp Packaging/Info.plist "$APP_PATH/Contents/Info.plist"
cp Packaging/icon.icns "$APP_PATH/Contents/Resources/icon.icns"
cp Packaging/com.yukiorita.MovieBar.Coordinator.plist "$APP_PATH/Contents/Library/LaunchAgents/"

# Coordinator + CLI ship as onedir/onefile bundles inside Contents/MacOS.
cp -R "$BUILD_DIR/pyinstaller-dist/moviebar-coordinator" "$APP_PATH/Contents/MacOS/moviebar-coordinator-dist"
ln -f "$APP_PATH/Contents/MacOS/moviebar-coordinator-dist/moviebar-coordinator" "$APP_PATH/Contents/MacOS/moviebar-coordinator"
cp "$BUILD_DIR/pyinstaller-dist/moviebarctl" "$APP_PATH/Contents/MacOS/moviebarctl"

# Bundled runtime registry + prompt rule samples travel with the app so a
# fresh install has mlx-video/ltx-2-mlx and the sample rules available offline.
mkdir -p "$APP_PATH/Contents/Resources/Runtimes" "$APP_PATH/Contents/Resources/Rules"
cp -R Runtimes/registry "$APP_PATH/Contents/Resources/Runtimes/"
cp -R Rules/. "$APP_PATH/Contents/Resources/Rules/"

echo "== 6/6: codesign ($CODESIGN_IDENTITY) =="
# ★ PyInstaller's onedir output (Contents/MacOS/moviebar-coordinator-dist/_internal/,
# hundreds of plain data files alongside one real executable) doesn't follow
# standard Framework/bundle layout. `codesign --deep` — and even a plain,
# non-deep sign — on the outer .app walks that tree looking for "nested
# code" and reliably fails against arbitrary files in it ("code object is
# not signed at all", "bundle format unrecognized"). This is a known class
# of friction between codesign's bundle-format assumptions and PyInstaller
# onedir trees embedded inside a .app, not a MovieBar-specific bug — signing
# the onedir subtree deeply *in isolation* first (before it's nested inside
# the outer bundle) avoids it.
if [[ "$CODESIGN_IDENTITY" == "-" ]]; then
    codesign --force --deep --sign "$CODESIGN_IDENTITY" \
        "$APP_PATH/Contents/MacOS/moviebar-coordinator-dist" 2>/dev/null || true
    codesign --force --sign "$CODESIGN_IDENTITY" "$APP_PATH/Contents/MacOS/moviebarctl" 2>/dev/null || true
    codesign --force --sign "$CODESIGN_IDENTITY" "$APP_PATH/Contents/MacOS/MovieBar" 2>/dev/null || true
    if codesign --force --sign "$CODESIGN_IDENTITY" "$APP_PATH" 2>/tmp/moviebar-codesign-app.err; then
        echo "  top-level bundle signed (ad-hoc)."
    else
        echo "  WARNING: could not sign the top-level .app bundle (PyInstaller onedir nesting; see /tmp/moviebar-codesign-app.err)."
        echo "  Individual binaries are still ad-hoc signed; the DMG remains usable via right-click > Open."
    fi
else
    find "$APP_PATH/Contents/MacOS" -type f -perm +111 -print0 | while IFS= read -r -d '' bin; do
        codesign --force --options runtime --timestamp="${CODESIGN_TIMESTAMP:-}" \
            --sign "$CODESIGN_IDENTITY" --entitlements Packaging/entitlements.plist "$bin"
    done
    codesign --force --deep --options runtime --entitlements Packaging/entitlements-app.plist \
        --sign "$CODESIGN_IDENTITY" "$APP_PATH"
fi

echo "== packaging DMG =="
DMG_STAGING="$BUILD_DIR/dmg-staging"
rm -rf "$DMG_STAGING" && mkdir -p "$DMG_STAGING"
cp -R "$APP_PATH" "$DMG_STAGING/"
ln -s /Applications "$DMG_STAGING/Applications"
rm -f "$BUILD_DIR/$DMG_NAME"
hdiutil create -volname "MovieBar $VERSION" -srcfolder "$DMG_STAGING" -ov -format UDZO "$BUILD_DIR/$DMG_NAME"

echo
echo "done: $BUILD_DIR/$DMG_NAME"
echo "sha256: $(shasum -a 256 "$BUILD_DIR/$DMG_NAME" | awk '{print $1}')"
echo
if [[ "$CODESIGN_IDENTITY" == "-" ]]; then
    echo "NOTE: ad-hoc signed (no Developer ID set) — first launch needs a right-click > Open (design doc §19.4 item 6, §25 item 6)."
fi
