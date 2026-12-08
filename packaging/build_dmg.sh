#!/usr/bin/env bash
#
# Build Unreal2Unity.app and wrap it in an unsigned .dmg.
#
#   ./packaging/build_dmg.sh            # build app + dmg
#   ./packaging/build_dmg.sh --app-only # stop after the .app
#
# Run from the repository root. Requires PyInstaller and a Python whose Tkinter
# is Tk 8.6+ (see packaging/README.md) — the check below refuses to build
# against macOS system Tk 8.5, which hangs on current macOS.

set -euo pipefail

APP_NAME="Unreal2Unity"
VERSION="0.4.0"

# --lite builds without the bundled UT99 asset libraries: a much smaller
# download for people who already own the game. The converter is identical;
# it just resolves textures, sounds and meshes from their own installation.
LITE=0
ARGS=()
for arg in "$@"; do
    case "$arg" in
        --lite) LITE=1 ;;
        *) ARGS+=("$arg") ;;
    esac
done
set -- "${ARGS[@]+"${ARGS[@]}"}"
if [ "$LITE" = "1" ]; then
    export U2U_LITE=1
    SUFFIX="-lite"
else
    SUFFIX=""
fi
PYTHON="${PYTHON:-python3}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$ROOT/dist"
DMG="$DIST/$APP_NAME-$VERSION$SUFFIX.dmg"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

cd "$ROOT"

# ---- preflight -------------------------------------------------------------
echo "==> Using $($PYTHON -c 'import sys; print(sys.executable)')"

TK_VERSION="$($PYTHON -c 'import tkinter; print(tkinter.TkVersion)' 2>/dev/null || echo "none")"
if [ "$TK_VERSION" = "none" ]; then
    echo "error: this Python has no Tkinter. Install one that does, e.g." >&2
    echo "       brew install python@3.12 python-tk@3.12" >&2
    echo "       then re-run with:  PYTHON=/opt/homebrew/bin/python3.12 $0" >&2
    exit 1
fi
if $PYTHON - <<'EOF'
import sys, tkinter
sys.exit(0 if float(tkinter.TkVersion) < 8.6 else 1)
EOF
then
    echo "error: Tk $TK_VERSION is too old. macOS system Tk 8.5 is deprecated and" >&2
    echo "       hangs on current macOS — the bundled app would never draw." >&2
    echo "       Install Tk 8.6+:  brew install python@3.12 python-tk@3.12" >&2
    echo "       then re-run with: PYTHON=/opt/homebrew/bin/python3.12 $0" >&2
    exit 1
fi
echo "==> Tk $TK_VERSION OK"

if ! $PYTHON -m PyInstaller --version >/dev/null 2>&1; then
    echo "error: PyInstaller is missing. Install it with:" >&2
    echo "       $PYTHON -m pip install pyinstaller" >&2
    exit 1
fi

# ---- tests -----------------------------------------------------------------
echo "==> Running tests"
for t in convert unr texture sky unitypackage bsp procedural gameplay mesh; do
    $PYTHON "tests/test_$t.py" >/dev/null || { echo "tests/test_$t.py FAILED" >&2; exit 1; }
done
echo "    all suites passed"

# ---- build -----------------------------------------------------------------
echo "==> Building $APP_NAME.app"
rm -rf "$ROOT/build" "$DIST/$APP_NAME.app" "$DIST/$APP_NAME"
$PYTHON -m PyInstaller packaging/unreal2unity.spec --noconfirm --distpath "$DIST" \
    --workpath "$ROOT/build" >/dev/null

[ -d "$DIST/$APP_NAME.app" ] || { echo "error: no .app produced" >&2; exit 1; }

# An unsigned bundle still gets a quarantine flag from the browser it is
# downloaded with; an ad-hoc signature at least keeps it launchable locally.
echo "==> Ad-hoc signing (not notarised)"
codesign --force --deep --sign - "$DIST/$APP_NAME.app" 2>/dev/null \
    || echo "    codesign unavailable; continuing unsigned"

if [ "${1:-}" = "--app-only" ]; then
    echo "==> Done: $DIST/$APP_NAME.app"
    exit 0
fi

# ---- dmg -------------------------------------------------------------------
echo "==> Building $(basename "$DMG")"
cp -R "$DIST/$APP_NAME.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"          # drag-to-install target
cat > "$STAGE/READ ME FIRST.txt" <<'TXT'
Unreal -> Unity Map Converter

INSTALL
  Drag Unreal2Unity.app onto the Applications folder shown here.

FIRST LAUNCH — please read, macOS will block it
  This app is not notarised by Apple, so the first time you open it macOS
  will refuse and may say the app is "damaged". It is not damaged; macOS
  says that about any downloaded app without an Apple developer signature.

  On macOS 15 (Sequoia) and later:
    1. Double-click the app once and dismiss the warning.
    2. Open System Settings > Privacy & Security.
    3. Scroll down: "Unreal2Unity.app was blocked" -> click Open Anyway.
    4. Confirm. Every later launch works normally.

  On macOS 14 and earlier:
    Right-click (or Control-click) the app, choose Open, then Open again.

  If it still will not start, this always works — open Terminal and run:
    xattr -dr com.apple.quarantine /Applications/Unreal2Unity.app

USE
  1. Add map...  -> pick a UT99 .unr package (or a .t3d export)
  2. Convert
  3. The output folder contains a .unitypackage. In Unity:
     double-click it, press Import, then
     Tools > Unreal2Unity > Import scene.json...

WHAT IT CONVERTS
  Level geometry, textures and materials, the skybox, doors and lifts,
  triggers, water/slime/pain zones, ambient sound, decorations and pickups,
  lights, and the bot navigation graph.
TXT

if [ "$LITE" = "1" ]; then
cat >> "$STAGE/READ ME FIRST.txt" <<'TXT'

THIS IS THE LITE BUILD — it needs Unreal Tournament installed
  A .unr map stores almost nothing itself: it references textures, sounds
  and meshes by name, and they live in UT's own package files. The lite
  build does not carry those, so it reads them from your installation.

  It looks in these places automatically:
    ~/Library/Application Support/Unreal Tournament/{Textures,Sounds,Music,System}
    /Applications/UnrealTournament.app/Contents/MacOS/{Textures,Sounds,System}

  If yours is elsewhere, point the app at it with the
  "Extra textures folder" box, or convert from the command line with
  --textures-dir.

  Anything it cannot find is listed in scene.json and on screen — the
  conversion still succeeds, it just comes out with fewer materials.

  Want it to work without UT99 installed? Download the full build
  instead; it carries the asset libraries.
TXT
else
cat >> "$STAGE/READ ME FIRST.txt" <<'TXT'

  Textures, sounds and meshes are bundled, so UT99 does not need to be
  installed. (A smaller "lite" build is available if you already own the
  game and would rather not download them again.)
TXT
fi

rm -f "$DMG"
mkdir -p "$DIST"
hdiutil create -volname "$APP_NAME $VERSION${SUFFIX}" -srcfolder "$STAGE" \
    -ov -format UDZO "$DMG" >/dev/null

echo "==> Done"
echo "    app: $DIST/$APP_NAME.app"
echo "    dmg: $DMG"
du -h "$DMG" | awk '{print "    size:", $1}'
