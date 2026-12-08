# Packaging the desktop app

Builds `Unreal2Unity.app` and an unsigned `Unreal2Unity-<version>.dmg`.

```bash
PYTHON=/opt/homebrew/bin/python3.12 ./packaging/build_dmg.sh
```

## You need a Python with Tk 8.6+

**This is the one real gotcha.** macOS ships Python with **Tk 8.5**, which Apple
deprecated years ago and which no longer works on current macOS: a Tkinter
window opens but never draws its widgets, and `update()` hangs indefinitely.
An app bundled against it looks like a blank window.

Check what you have:

```bash
python3 -c "import tkinter; print(tkinter.TkVersion)"
```

`8.5` will not do. `build_dmg.sh` refuses to build against it rather than
producing a broken bundle. Get a working one with either:

```bash
brew install python@3.12 python-tk@3.12          # Homebrew
```

or the [python.org installer](https://www.python.org/downloads/macos/), which
bundles Tk 8.6. Then point the build at it via `PYTHON=…`.

You also need PyInstaller in that same interpreter:

```bash
/opt/homebrew/bin/python3.12 -m pip install pyinstaller
```

## What ends up in the bundle

| | |
|---|---|
| `unreal2unity/` | the converter itself — stdlib only |
| `unity/*.cs` | the Unity importer + sky component, copied into every `.unitypackage` the app writes |
| `unreal2unity/textures/` | *optional* `.utx` texture library (see below) |
| `unreal2unity/sounds/` | *optional* `.uax`/`.umx` audio, plus extracted built-ins |
| `unreal2unity/scripts/` | *optional* `.u` packages, for decoration meshes |

Two builds come out of the same tree:

| | size | needs UT99 installed |
|---|---|---|
| `./packaging/build_dmg.sh` | ~320 MB | no — assets are bundled |
| `./packaging/build_dmg.sh --lite` | ~11 MB | yes — reads them from the install |

### Bundling assets

A `.unr` references its textures and sounds by name into external packages, so
without them a converted map comes out silent and untextured. Both directories
below are git-ignored: these assets are not redistributed through this
repository, only through a `.dmg` you build and distribute yourself.

```bash
UT=~/Library/Application\ Support/Unreal\ Tournament

# Textures — roughly 280 MB
mkdir -p unreal2unity/textures
cp "$UT"/Textures/*.utx unreal2unity/textures/

# Sounds and music — roughly 104 MB
mkdir -p unreal2unity/sounds
cp "$UT"/Sounds/*.uax unreal2unity/sounds/
cp "$UT"/Music/*.umx unreal2unity/sounds/

# Meshes for decorations, weapons and pickups — every script package that
# contains any. Roughly 82 MB.
mkdir -p unreal2unity/scripts
for f in Engine UnrealShare UnrealI Botpack relics epiccustommodels SkeletalChars; do
  cp "/Applications/UnrealTournament.app/Contents/MacOS/System/$f.u" unreal2unity/scripts/
done

# UT's built-in sounds live in .u script packages. Shipping those whole costs
# 77 MB for a handful of clips, so extract them as loose files instead (~17 MB).
python - <<'EOF'
import sys; sys.path.insert(0, ".")
from unreal2unity import sound
UT = "/Applications/UnrealTournament.app/Contents/MacOS/System"
print(sound.extract_builtins(
    [f"{UT}/UnrealShare.u", f"{UT}/UnrealI.u", f"{UT}/Botpack.u"],
    "unreal2unity/sounds"))
EOF

./packaging/build_dmg.sh
```

With all three, the bundle covers **every texture and all 220 sounds** the 84
shipped UT99 maps reference, so the app is fully self-contained.

Without them the app still finds assets automatically on any machine that has
UT99 installed, and reports whatever it could not resolve.

## Signing

The build is **unsigned** (ad-hoc signed at most). On first launch macOS shows
*"unidentified developer"* or *"damaged and can't be opened"*. The workaround —
right-click → Open, once — is spelled out in the `READ ME FIRST.txt` placed
inside the `.dmg`.

To sign properly you need a paid Apple Developer account:

```bash
codesign --force --deep --options runtime \
         --sign "Developer ID Application: Your Name (TEAMID)" \
         dist/Unreal2Unity.app
xcrun notarytool submit dist/Unreal2Unity-0.3.0.dmg \
      --apple-id you@example.com --team-id TEAMID --wait
xcrun stapler staple dist/Unreal2Unity-0.3.0.dmg
```

## Windows

Not set up yet. The spec is macOS-specific (`BUNDLE`, `.app`, `.dmg`); a
Windows build would use the same `Analysis`/`EXE` blocks with `console=False`
and a one-file `EXE`, then an installer of your choosing.
