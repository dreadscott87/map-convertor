# map-convertor — Unreal → Unity

Drop in an old **Unreal Engine** map, get a **Unity-ready** version out.

`unreal2unity` is a small, dependency-free Python tool that reads a classic
Unreal level — either a raw **`.unr` package** (UT99/UE1) or a `.t3d` text
export — and produces:

- **`scene.json`** — every placed thing in the level (lights, player starts,
  teleporters, pickups) in Unity coordinates: metres, Y-up, Unity-handed.
- **`geometry.obj`** — the level's CSG brushwork welded into a single mesh with
  UVs, same coordinate space, ready to import.
- **`geometry.mtl` + `textures/`** — one material per Unreal texture, and the
  textures themselves decoded to PNG.
- **`skybox.obj`** — the level's sky room, kept out of the playable mesh and
  re-centred so a Unity sky camera can sit at its origin.
- **`<MapName>.unitypackage`** — all of the above plus the Unity importer
  scripts, in one file you double-click to import.

A bundled **Unity editor script** reads `scene.json` and rebuilds the level in
your scene with one menu click.

> Why this exists: it grew out of reverse-engineering the classic UT map
> **CTF-Face ("Facing Worlds")** and replicating it inside a Unity game. This
> generalises that ad-hoc pipeline into a reusable tool.

## Bring your own Unreal Tournament files

This repository contains **only the converter's code**. No Unreal Tournament
maps, textures, sounds or meshes are included, and none are in the published
`.dmg`. Unreal Tournament content belongs to Epic Games and the original map
authors, so you supply it from your own copy of the game:

- **Maps** — point the tool at a `.unr` from your UT99 `Maps` folder, or a
  `.t3d` export from UnrealEd.
- **Textures, sounds and decoration meshes** — the converter finds these in
  your UT99 install automatically on macOS
  (`~/Library/Application Support/Unreal Tournament` and
  `/Applications/UnrealTournament.app`). If yours lives somewhere else, pass
  `--textures-dir /path/to/Textures` (you can repeat it). Anything it can't
  find is listed in the output rather than silently dropped.

See [`samples/README.md`](samples/README.md) for how to export a `.t3d`.

---

## Install

### Desktop app (Windows)

Extract **Unreal2Unity-Windows.zip** into a writable folder. Install
[Python 3.12 for Windows](https://www.python.org/downloads/windows/) with
Tcl/Tk and the Python launcher. Double-click **Run Unreal2Unity.cmd**.
Choose **Add map…**, select your map and press **Convert**. Choose a writable
output directory if your game is installed under Program Files.

To make a standalone app, double-click **Build Windows.cmd** on Windows.
This downloads PyInstaller into a local virtual environment and creates
`dist/Unreal2Unity.exe`. The executable includes the Unity scripts and runs
without Python. Both launch options use your own game asset libraries.

From a source checkout, run `python packaging/windows_zip.py` to create
the source ZIP in `dist` on any platform.

### Desktop app (macOS)

Download `Unreal2Unity-<version>.dmg`, drag the app to Applications. It is
**unsigned**, so the first launch needs a right-click → Open (see the
`READ ME FIRST.txt` inside the `.dmg`). Add a map, press Convert, and you get a
`.unitypackage` to drop into Unity.

Build it yourself with [`packaging/build_dmg.sh`](packaging/README.md) — note
that needs a Python with **Tk 8.6+**, because macOS system Tk 8.5 is broken on
current macOS.

### Command line

No dependencies — Python 3.8+ only.

```bash
git clone https://github.com/dreadscott87/map-convertor
cd map-convertor
pip install -e .          # gives you the `unreal2unity` command
```

Or run it straight from the source tree without installing:

```bash
python -m unreal2unity.cli convert MyLevel.unr -o out/
```

## Use

Point it at a map. Raw UT99 packages work directly — no editor step:

```bash
unreal2unity convert "CTF-Face]III[.unr" -o out/     # raw UE1 package
unreal2unity convert MyLevel.t3d          -o out/     # or a .t3d text export
```

```
Converted 'Facing WorldsIII' -> out/
  brushes:        435
  lights:         146
  player starts:  20
  teleporters:    20
  pickups:        150
  sky:            30 brushes in 2 zone(s), split into its own mesh
  textures:       67
  not found:      3 texture(s) from Engine (1), GreatFire (2)
  wrote:          scene.json, geometry.obj, skybox.obj, skybox_1.obj, geometry.mtl, textures/ in out/
```

Options:

| Flag | Default | Meaning |
|------|---------|---------|
| `-o, --out` | `./out` | output directory |
| `--uu-per-metre` | `43.33` | world scale — Unreal Units per Unity metre |
| `--no-textures` | off | skip texture extraction (mesh only, no UVs or materials) |
| `--no-unitypackage` | off | skip the `.unitypackage`, leaving loose files |
| `--textures-dir DIR` | — | extra folder to search for `.utx` packages (repeatable) |

`--uu-per-metre` controls how big the map comes out. The default `43.33` comes
from UT99 itself: `Botpack.TournamentPlayer` is `CollisionRadius=17`,
`CollisionHeight=39` — a capsule 78 UU tall — so 78 UU / 1.8 m = 43.33. That
keeps doorways, ledge gaps and jump distances walkable at the proportions the
original game had. Raise it to shrink the level, lower it to grow it.

The previous default was `52.5`, which is the UT2003/UE2 figure; on a UT99 map
it produces a level about 21% undersized (the 78 UU player-space lands at
1.49 m), and every actor position inherits that error. Pass `--uu-per-metre 52.5`
for UT2003/UT2004 content.

## Input formats

| Format | Support |
|--------|---------|
| `.unr` (UE1 / UT99, package version 60–69) | **read directly** — just drag the map in |
| `.t3d` (text export, UE1/UE2) | read directly |
| `.ut2` / `.unr` from UE2+ (UT2003/2004) | not yet — export to `.t3d` first |

Both readers produce the same internal level model, so everything downstream is
identical. For engines newer than UE1, export a `.t3d` from the original editor:

- **UnrealEd (UT99 / UT2004):** `File → Export → Unreal Text (*.t3d)`, or on the
  console: `EXPORT LEVEL TEXT FILE=MyLevel.t3d`.

See [`samples/README.md`](samples/README.md) for more.

## Textures

A `.unr` stores textures **by reference**, not by value — CTF-Face names 69
textures living in 14 separate `.utx` packages. The converter follows those
references, decodes the 8-bit paletted mipmaps and their palettes to PNG, and
writes a `.mtl` binding each one to the faces that use it.

It looks for `.utx` packages in this order: any `--textures-dir` you pass, the
map's own folder, a `unreal2unity/textures/` library bundled with the tool, then
your UT99 install (`~/Library/Application Support/Unreal Tournament/Textures`
and `/Applications/UnrealTournament.app/…` on macOS). The published macOS `.dmg` is the **lite**
build, which has no bundled assets, so it reads them from your own UT99 install.

### Procedural textures

UE1 generates fire, water, ice and waves every frame rather than storing them,
so they need recovering rather than reading:

| class | how it is recovered |
|---|---|
| `WetTexture`, `IceTexture` | follow `SourceTexture` — the **real bitmap** they ripple over |
| `FireTexture` | re-run UT's spark/heat automaton through the object's palette |
| `WaveTexture` | simulate interfering ripples |
| `ScriptedTexture` | placeholder — a canvas UnrealScript drew into at runtime |

Simulated ones are flagged `approximate` in `scene.json` and are never
presented as extracted data: UT seeds its sparks at runtime and does not save
them, so the result looks like the original rather than matching it. Output is
seeded from the texture name, so a map always converts identically.

They also **animate**: a short loop of frames is written per texture, and
`Unreal2UnityAnimatedTexture` cycles them on the shared material so every
surface using that texture moves together, as in UT. Frames are separate images
rather than a sprite sheet, because Unreal UVs run past 0..1 to tile and an
atlas would break that.

Anything unresolved is listed by name in `scene.json` under
`meta.textures_missing` and summarised on the console, never dropped silently.
A material is still emitted so the mesh binding stays valid.

`.t3d` exports record a texture's *name* but not the package it came from, so
those are resolved by searching the available packages by name — which can pick
the wrong one when two packages share a texture name. `.unr` input has no such
ambiguity.

## The skybox

Unreal Engine 1 has no cubemap. The sky is a **real room** built out of brushes,
parked far from the playable space with a `SkyZoneInfo` actor inside it. At
render time UT draws that room first, from the actor's position, using the
player camera's *rotation* but not its *position* — so the sky turns as you look
around but never shifts as you walk. Surfaces flagged `PF_FakeBackdrop` are the
windows onto it.

Welded into one mesh, that room is a 320-metre box that swallows the level. So
the converter separates them: the sky room is the brush whose bounding box
encloses a `SkyZoneInfo`, plus anything overlapping it (moons, nebulae, distant
cities). It goes to `skybox.obj`, re-centred on the `SkyZoneInfo`.

The Unity importer then reproduces UT's setup rather than approximating it:

| | |
|---|---|
| `SkyCamera` | depth `-10`, Clear Flags *Solid Color*, culls to the `Sky` layer |
| Main camera | depth `0`, Clear Flags *Depth Only*, `Sky` layer unchecked |
| `Unreal2UnitySky` | copies the main camera's rotation each frame — never its position |

Faces flagged `Invisible`, `Portal` or `FakeBackdrop` are dropped from the
playable mesh, so the sky shows through the windows exactly where UT put them.

A level may ship more than one sky — 11 of UT99's 84 maps do. They are not
per-region: UE1 has **no zone-to-sky mapping at all**. No shipped map sets
`ZoneInfo.SkyZone`, and every `ZoneInfo` runs the same `LinkToSkybox()` at
`PreBeginPlay`, choosing by *detail level*. The pairs are always one detailed
sky and one cut-down one. The converter implements that rule, preferring the
detailed sky, writes it as `skybox.obj` and flags it `primary` in `scene.json`;
the others are written alongside.

## Zones

UE1 divides a level into **zones** through the BSP — water, slime, pain, fog,
per-zone gravity. None of that is in the brushwork: a brush says what was
carved, not what the carving produced. So the converter reads the level's BSP,
and a zone's volume comes out as the union of its convex cells.

`scene.json` gets a `zones` array: index, the `ZoneInfo` actor and its class,
its properties, and — for zones that actually do something at runtime — the
volume as a list of boxes. A merely *named* zone (CTF-Face's "Red Base") is
reported without a volume, since it needs no collider.

The Unity importer turns each into a `Unreal2UnityZone` with one trigger
collider per cell, carrying damage, the water/pain/fog flags, gravity, friction
and fog settings. `Unreal2UnityZone` forwards damage via an event and a
`Unreal2UnityDamage` message rather than assuming a damage model.

| map | zone | recovered |
|---|---|---|
| DM-Crono | `SlimeZone0` | 13 cells, 90 damage/sec, 31.7 × 2.4 × 21.9 m |
| CTF-Face | `ZoneInfo0` | 9 cells, pain + no-inventory, 200 damage/sec — the void below the towers |

The decode is checked against the file itself: every actor's `FPointRegion`
records the zone the engine computed for it, so pushing each actor through the
tree must reproduce it. **1855 of 1859** actors agree across both test maps.

## Decorations

Torches, flares, fans, weapons and pickups are **vertex meshes** living in
`.u` script packages, not in the map — and a map never says which one an actor
draws. Across all 84 shipped UT99 maps exactly *one* actor of 80567 records a
`Mesh` property; every decoration leaves it at the class default. So the
converter reads class defaults out of the script packages to find, for example,
that `TorchFlame` draws `FlameM`.

Each distinct mesh is written once as `mesh_<Name>.obj` and shared by every
actor using it, with position, rotation and `DrawScale` applied per actor.
**5667 decorations across 115 classes** convert from the shipped maps.

## Into Unity

Every conversion writes a `.unitypackage` containing the meshes, materials,
textures and both editor scripts:

```
Assets/Unreal2Unity/<MapName>/   geometry.obj, skybox.obj, .mtl, scene.json, textures/
Assets/Unreal2Unity/Editor/      Unreal2UnityImporter.cs
Assets/Unreal2Unity/             Unreal2UnitySky.cs
```

1. Double-click the `.unitypackage` (or **Assets → Import Package → Custom
   Package…**) and press **Import**.
2. **Tools → Unreal2Unity → Import scene.json…**, pick
   `Assets/Unreal2Unity/<MapName>/scene.json`.

Tested against **Unity 6 (6000.4.6f1)**. The importer builds its own materials
under `<MapName>/Materials/`, picking a shader for the active render pipeline
(URP/HDRP `Lit`, else built-in `Standard`), so it does not depend on Unity's
OBJ/MTL material generation — which resolves texture paths at model-import time
and quietly produces untextured materials when a package delivers meshes before
images.

To drive it from your own script or a batch build:

```csharp
Unreal2Unity.Unreal2UnityImporter.ImportSceneJson("Assets/Unreal2Unity/MyMap/scene.json");
```

The loose files are written alongside too, so you can drag the folder into
`Assets/` by hand instead if you prefer.

> **Keep the file names together.** `geometry.obj` names its material library
> (`mtllib geometry.mtl`), and the `.mtl` names `textures/*.png` by relative path.
> Rename or separate any of them and Unity imports the mesh with a single
> default material, so the level renders flat grey. The importer logs a warning
> when it sees this. Rename the folder, not the files.

It builds a `UnrealLevel` GameObject with child groups: `Geometry` (textured
mesh + collider), `SkyGeometry` + `SkyCamera`, `Lights`, `PlayerStarts`,
`Teleporters`, `Pickups` — all positioned in metres, Y-up.

---

## How the conversion works

### Coordinate system

Unreal is left-handed, **Z-up** (`+X` forward, `+Y` right, `+Z` up). Unity is
left-handed, **Y-up** (`+X` right, `+Y` up, `+Z` forward). Mapping axis-to-axis
by meaning and preserving handedness:

```
unity.x = unreal.Y   (right   → right)
unity.y = unreal.Z   (up      → up)
unity.z = unreal.X   (forward → forward)
```

…then scaled from Unreal Units to metres. That is a rotation of the axes, not a
mirror, so on its own it changes no winding.

The `.obj` files are the exception: OBJ is right-handed, and Unity's importer
negates X on the way in. So the converter writes every OBJ vertex with X already
negated, and reverses each face to match. After import the mesh sits exactly
where `scene.json` places the actors. A consumer reading the OBJ directly, not
through Unity, should negate X again.

Brushes are placed the way UnrealEd's CSG does it: `PrePivot` is subtracted,
then `MainScale`, rotation, `PostScale` and `Location` are applied. A brush's own
polygons face outwards. UT draws an **added** brush from outside and a
**subtracted** one — a room — from inside, so subtracted brushes are flipped,
and so is any brush whose scale mirrors it. Most UT99 brushes carry
`MainScale` Z=-1. The editor's red builder brush (`CSG_Active`) is not level
geometry and is skipped.

### Rotations

Unreal rotators are 16-bit (`65536 == 360°`). Player-start yaw is converted to a
Unity Y-rotation (negated, because Unreal forward `+X` maps to Unity `+Z`).
Rotated brushes are transformed in Unreal space before the axis swap.

### Lights

Unreal light colour is HSV with an **inverted saturation** channel
(`LightSaturation` 255 = white, 0 = fully saturated). Hue/Saturation/Brightness
(0–255 each) are converted to linear RGB; the raw values are preserved in
`scene.json` so you can retune in Unity.

### What's carried across

| Unreal actor | Output |
|--------------|--------|
| `Brush` | welded into `geometry.obj`, with UVs and a material per texture |
| `SkyZoneInfo` + its room | `skybox.obj` + a Unity sky camera |
| `Light` (+ Spot/Trigger variants) | point light: pos, colour, intensity, range |
| `PlayerStart` | position + facing yaw |
| `Teleporter` / `VisibleTeleporter` | position + `tag`/`url` link |
| weapons, ammo, armour, pickups | position + class name |

---

## Tested on every UT99 map

The whole pipeline runs over all **84 maps** in a UT99 install:

    converted 84/84            failures: 0
    textures resolved 4160 / 4160 (100%)
    maps with a sky: 47        maps with zone volumes: 51
    total zone cells: 10671

Every texture every map references now resolves — extracted where pixels exist,
simulated where UT generated them.

## Validated on a real map

Built and tested end-to-end against **CTF-Face** (UT99). Parser counts match
the source exactly: **435** brushes, **146** lights, **20** player starts,
**20** teleporters — producing a **12.5k-vertex / 6k-triangle** mesh with
correct bounds for the map's twin-tower layout.

The `.unr` reader is validated by differing it against the `.t3d` export of the
same map: all **1159** shared actors match by name with **zero** mismatches in
position, rotation, light properties or teleporter links, and the brushwork
agrees to the vertex — **3289** polygons / **12596** vertices, identical. Both
paths emit the same `scene.json` entities and the same mesh.

## Limitations (v1)

- Binary packages are **UE1 only** (UT99). UE2+ (`.ut2`) needs a `.t3d` export.
- Brush CSG is baked as visible geometry — subtractive/additive boolean ops are
  **not** re-evaluated; every brush polygon is emitted (minus invisible, portal
  and fake-backdrop faces), facing the way its operation implies. Surfaces UT
  would have carved away are still there, behind the ones you see.
- Particle/emitter actors are not yet converted.

## Develop

```bash
python tests/test_convert.py     # .t3d parser + conversion
python tests/test_unr.py         # .unr binary reader
python tests/test_texture.py     # texture decoding, PNG, UVs, materials
python tests/test_sky.py         # skybox separation, PolyFlags
python tests/test_bsp.py         # BSP zone decoding and volumes
python tests/test_procedural.py  # fire/water/ice simulation and animation
python tests/test_gameplay.py    # triggers, ambient sound, sound extraction
python tests/test_mesh.py        # vertex meshes and class defaults
python tests/test_unitypackage.py  # .unitypackage archive format
python -m pytest                 # or all at once
```

`tests/test_unr.py` builds a synthetic UE1 package in memory, so it needs no
map files. To additionally exercise a real one:

```bash
UNREAL2UNITY_TEST_UNR=/path/to/Map.unr python tests/test_unr.py
UNREAL2UNITY_TEST_UTX=/path/to/Textures.utx python tests/test_texture.py
```

Layout:

```
unreal2unity/
  t3d.py        # .t3d text parser    → Level/Actor/Polygon
  unr.py        # .unr binary reader  → the same Level/Actor/Polygon
  texture.py    # UE1 .utx/UTexture/UPalette → PNG
  sky.py        # SkyZoneInfo room detection, PolyFlags
  bsp.py        # level BSP -> zones, volumes
  procedural.py # fire/water/ice/wave textures
  mesh.py       # UE1 vertex meshes (LodMesh)
  classes.py    # class default properties from .u packages
  sound.py      # .uax/.umx sound and music extraction
  unitypackage.py  # writes the .unitypackage
  gui.py        # Tkinter desktop front end
  convert.py    # Unreal→Unity coords, rotators, light colour
  emit.py       # → scene.json + geometry.obj + skybox.obj + geometry.mtl
  cli.py        # `unreal2unity convert ...`
unity/
  Unreal2UnityImporter.cs   # Editor importer for scene.json
  Unreal2UnitySky.cs        # runtime sky camera (UE1-style skybox)
  Unreal2UnityZone.cs       # runtime zone volume (water/slime/pain)
  Unreal2UnityAnimatedTexture.cs  # plays procedural texture frames
tests/
  test_convert.py
  test_unr.py
  test_texture.py
  test_sky.py
  test_unitypackage.py
  test_bsp.py
  test_procedural.py
packaging/
  unreal2unity.spec   # PyInstaller -> Unreal2Unity.app
  build_dmg.sh        # -> Unreal2Unity-<version>.dmg
  launcher.py
```

Both readers emit the same `Level`/`Actor`/`Polygon` objects, so `convert.py`,
`emit.py`, the CLI and the Unity importer are format-agnostic.

## License

MIT — see [LICENSE](LICENSE).
