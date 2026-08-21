#!/usr/bin/env bash
# Sanity-checks a built DMG before it's published (design doc §22.4 Phase 5).
# Usage: scripts/verify-release.sh [path-to-dmg]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DMG="${DMG:-MovieBar-1.0.0}"
DMG_PATH="${1:-$REPO_ROOT/.build/release-app/$DMG}"

if [[ ! -f "$DMG_PATH" ]]; then
    echo "error: DMG not found at $DMG_PATH (build it with scripts/build-release.sh first)" >&2
    exit 1
fi

echo "== sha256 =="
shasum -a 256 "$DMG_PATH"

echo "== mounting =="
MOUNT_DIR="$(mktemp -d)"
hdiutil attach "$DMG_PATH" -mountpoint "$MOUNT_DIR" -nobrowse -quiet
trap 'hdiutil detach "$MOUNT_DIR" -quiet || true' EXIT

APP_PATH="$MOUNT_DIR/MovieBar.app"
if [[ ! -d "$APP_PATH" ]]; then
    echo "error: MovieBar.app not found inside DMG" >&2
    exit 1
fi

echo "== Info.plist version =="
PLIST_VERSION="$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP_PATH/Contents/Info.plist")"
INIT_VERSION_IN_DIST="$(strings "$APP_PATH/Contents/MacOS/moviebar-coordinator" 2>/dev/null | grep -m1 -E '^[0-9]+\.[0-9]+\.[0-9]+$' || echo "?")"
echo "  Info.plist: $PLIST_VERSION"
echo "  (coordinator binary version string best-effort: $INIT_VERSION_IN_DIST)"

echo "== codesign --verify =="
codesign --verify --deep --strict --verbose=2 "$APP_PATH" || echo "  (expected to warn for ad-hoc/unsigned builds — design doc §25 item 6)"

echo "== gatekeeper assessment =="
spctl --assess --type execute --verbose "$APP_PATH" || echo "  (expected to fail without notarization — design doc §25 item 6)"

echo "== required files present =="
for f in \
    "Contents/MacOS/MovieBar" \
    "Contents/MacOS/moviebar-coordinator" \
    "Contents/MacOS/moviebarctl" \
    "Contents/Library/LaunchAgents/com.yukiorita.MovieBar.Coordinator.plist" \
    "Contents/Resources/icon.icns"; do
    if [[ -e "$APP_PATH/$f" ]]; then
        echo "  ok: $f"
    else
        echo "  MISSING: $f" >&2
        exit 1
    fi
done

echo
echo "verify-release: all checks completed for $DMG_PATH"
