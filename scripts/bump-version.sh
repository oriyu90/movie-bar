#!/usr/bin/env bash
# Bumps MovieBar's version everywhere the design doc's §22.6 checklist requires it.
# Missing even one spot makes the app refuse to start (Swift side treats a
# mismatched Coordinator version as stale and loops re-registering the service).
#
# Usage: scripts/bump-version.sh 0.2.0
set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "usage: $0 <new-version, e.g. 0.2.0>" >&2
    exit 2
fi

NEW_VERSION="$1"
if [[ ! "$NEW_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "error: version must look like X.Y.Z (got: $NEW_VERSION)" >&2
    exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

OLD_VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' Coordinator/moviebar/__init__.py)"
if [[ -z "$OLD_VERSION" ]]; then
    echo "error: could not read current version from Coordinator/moviebar/__init__.py" >&2
    exit 1
fi
echo "bumping MovieBar: $OLD_VERSION -> $NEW_VERSION"

replace() {
    local file="$1" pattern="$2" replacement="$3"
    if [[ ! -f "$file" ]]; then
        echo "  skip (not found yet): $file"
        return
    fi
    if ! grep -qE "$pattern" "$file"; then
        echo "  WARNING: pattern not found in $file — check it by hand" >&2
        return
    fi
    sed -i '' -E "s/${pattern}/${replacement}/" "$file"
    echo "  updated: $file"
}

replace "Coordinator/moviebar/__init__.py" \
    '__version__ = "[^"]*"' "__version__ = \"$NEW_VERSION\""

replace "Coordinator/pyproject.toml" \
    '^version = "[^"]*"' "version = \"$NEW_VERSION\""

# Info.plist's version keys sit on their own line from the <string> value, so
# this needs a plist-aware tool rather than a single-line sed pattern.
if command -v /usr/libexec/PlistBuddy >/dev/null 2>&1 && [[ -f Packaging/Info.plist ]]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $NEW_VERSION" Packaging/Info.plist
    CURRENT_BUILD="$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" Packaging/Info.plist)"
    /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $((CURRENT_BUILD + 1))" Packaging/Info.plist
    echo "  updated: Packaging/Info.plist (CFBundleShortVersionString, CFBundleVersion)"
fi

replace "scripts/build-release.sh" \
    '^VERSION="[^"]*"' "VERSION=\"$NEW_VERSION\""

replace "scripts/verify-release.sh" \
    '^DMG="\$\{DMG:-MovieBar-[^}]*' "DMG=\"\${DMG:-MovieBar-${NEW_VERSION}"

if [[ -f README.md ]]; then
    sed -i '' -E "s/Version: [0-9]+\.[0-9]+\.[0-9]+/Version: ${NEW_VERSION}/" README.md
    sed -i '' -E "s/MovieBar-[0-9]+\.[0-9]+\.[0-9]+\.dmg/MovieBar-${NEW_VERSION}.dmg/g" README.md
    echo "  updated: README.md"
fi

if [[ -f website/index.html ]]; then
    sed -i '' -E "s/\"softwareVersion\": *\"[0-9]+\.[0-9]+\.[0-9]+\"/\"softwareVersion\": \"${NEW_VERSION}\"/g" website/index.html
    sed -i '' -E "s/MovieBar-[0-9]+\.[0-9]+\.[0-9]+\.dmg/MovieBar-${NEW_VERSION}.dmg/g" website/index.html
    echo "  updated: website/index.html"
fi

if [[ -f website/sitemap.xml ]]; then
    TODAY="$(date -u +%Y-%m-%d)"
    sed -i '' -E "s#<lastmod>[0-9-]+</lastmod>#<lastmod>${TODAY}</lastmod>#" website/sitemap.xml
    echo "  updated: website/sitemap.xml (lastmod -> $TODAY)"
fi

cat <<EOF

Still manual (content, not mechanical substitution):
  - CHANGELOG.md: add a new "## $NEW_VERSION" section
  - RELEASE_NOTES_v${NEW_VERSION}.md: create (ja/en), fill in SHA-256 after building the DMG

Verify everything with:
  grep -rn "$OLD_VERSION" Coordinator Packaging scripts README.md website 2>/dev/null || echo "no stale references found"
EOF
