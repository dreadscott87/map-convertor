"""Extract Unreal Engine 1 sounds, and find the packages holding them.

A ``USound`` stores a complete file, not decoded samples, so extraction is
exact — no re-encoding and no quality loss. After the tagged properties::

    INDEX FileType     name index, in practice always "WAV"
    INDEX Size
    u8    Data[Size]   the file itself, starting "RIFF"

Sounds live in ``.uax`` packages, which are the same container format as
``.utx`` and ``.unr``. A map references them by name through its
``AmbientSound`` actors and through ``LevelInfo.Song``.

Some packages carry a 32-bit offset between ``FileType`` and ``Size``, the same
way texture mips do above package version 62. Rather than key on the version —
which was wrong for name tables and might be wrong here — the reader tries both
and keeps whichever lands exactly on the end of the object with a recognisable
file header.
"""

from __future__ import annotations

import glob
import os
import struct
import sys

from . import unr

# Where UT99 keeps its sound packages.
_SOUND_HINTS = (
    "~/Library/Application Support/Unreal Tournament/Sounds",
    "/Applications/UnrealTournament.app/Contents/MacOS/Sounds",
    "~/Library/Application Support/Unreal Tournament/Music",
    "/Applications/UnrealTournament.app/Contents/MacOS/Music",
    "C:/UnrealTournament/Sounds",
    "C:/UnrealTournament/Music",
)

# Tracker formats used by UT's music. Unity has no importer for these, so they
# are extracted and flagged rather than wired up to an AudioSource.
TRACKER_FORMATS = ("s3m", "it", "xm", "mod")

SOUND_EXTENSIONS = ("*.uax", "*.umx")

# Script packages carry sounds too — Botpack and UnrealShare hold the built-in
# ones — and are the same container format.
_SCRIPT_HINTS = (
    "~/Library/Application Support/Unreal Tournament/System",
    "/Applications/UnrealTournament.app/Contents/MacOS/System",
    "C:/UnrealTournament/System",
)


class Sound:
    """One extracted sound: the original file bytes, unmodified."""

    def __init__(self, name, package, data, extension="wav"):
        self.name = name
        self.package = package
        self.data = data
        self.extension = extension

    @property
    def is_music(self) -> bool:
        """Tracker music, which Unity cannot import as an AudioClip."""
        return self.extension in TRACKER_FORMATS

    @property
    def filename(self) -> str:
        return f"{self.name}.{self.extension}"

    def __repr__(self):
        return (f"Sound({self.package}.{self.name} "
                f"{len(self.data)} bytes .{self.extension})")


def _bundled_dirs():
    """Sound packages shipped with the converter, if any.

    Searched before any UT99 install, so a ``.dmg`` carrying its own library
    works on a machine with no UT99 at all. The ``sys._MEIPASS`` entries cover
    the frozen app, where data files sit beside the bundle rather than next to
    this source file.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    meipass = getattr(sys, "_MEIPASS", "")
    return [os.path.join(here, "sounds"),
            os.path.join(meipass, "unreal2unity", "sounds") if meipass else "",
            os.path.join(meipass, "sounds") if meipass else ""]


def find_package_files(extra_dirs=()) -> dict:
    """Map lowercase package name -> path for every sound package found."""
    found = {}
    roots = list(extra_dirs) + _bundled_dirs() + \
        [os.path.expanduser(p) for p in _SOUND_HINTS]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for pattern in SOUND_EXTENSIONS:
            for path in sorted(glob.glob(os.path.join(root, pattern))):
                name = os.path.splitext(os.path.basename(path))[0]
                found.setdefault(name.lower(), path)
    for root in [os.path.expanduser(p) for p in _SCRIPT_HINTS]:
        if not os.path.isdir(root):
            continue
        for path in sorted(glob.glob(os.path.join(root, "*.u"))):
            found.setdefault(os.path.basename(path)[:-2].lower(), path)
    return found


# Audio files sitting loose in a bundled sounds/ folder, rather than inside a
# package. UT's built-in sounds live in large .u script packages that are not
# worth shipping whole, so they are pre-extracted instead — see
# `extract_builtins` and packaging/README.md.
LOOSE_EXTENSIONS = ("*.wav", "*.ogg", "*.s3m", "*.it", "*.xm", "*.mod")


def find_loose_sounds(extra_dirs=()) -> dict:
    """Map lowercase sound name -> path for pre-extracted audio files."""
    found = {}
    roots = list(extra_dirs) + _bundled_dirs()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for pattern in LOOSE_EXTENSIONS:
            for path in sorted(glob.glob(os.path.join(root, pattern))):
                name = os.path.splitext(os.path.basename(path))[0]
                found.setdefault(name.lower(), path)
    return found


def extract_builtins(package_paths, out_dir: str) -> int:
    """Pull every sound out of the given packages as loose files.

    UT's built-in sounds live in ``Botpack.u``, ``UnrealShare.u`` and
    ``UnrealI.u`` — 77 MB of script packages for a handful of clips a map
    actually references. Extracting them once, at build time, keeps the app
    self-contained without shipping all of that.
    """
    os.makedirs(out_dir, exist_ok=True)
    written = 0
    for path in package_paths:
        if not os.path.isfile(path):
            continue
        try:
            package = open_package(path)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            continue
        for name, clip in load_sounds(package).items():
            destination = os.path.join(out_dir, clip.filename)
            if os.path.exists(destination):
                continue
            with open(destination, "wb") as fh:
                fh.write(clip.data)
            written += 1
    return written


def open_package(path: str):
    with open(path, "rb") as fh:
        package = unr.Package(fh.read())
    package._source_name = os.path.splitext(os.path.basename(path))[0]
    return package


def _read_sound(package, export):
    """Return ``(extension, data)`` for one USound or UMusic, or ``None``.

    The container is named by the object's own ``FileType`` — "WAV" for sounds,
    "s3m"/"it"/"xm" for music — which is more reliable than sniffing a header:
    tracker modules begin with a free-text song title and have no signature at
    the start of the file.

    Sounds and music differ in whether a 32-bit offset sits between the file
    type and the size. Both layouts are tried and the one that lands exactly on
    the end of the object wins.
    """
    end = export["offset"] + export["size"]
    for skip_offset in (False, True):
        try:
            r = package._body(export)
            package._skip_properties(r, end)
            file_type = r.index()
            extension = package.name(file_type).lower() if 0 <= file_type < len(package.names) else ""
            if skip_offset:
                r.u32()                      # position just past the data
            size = r.index()
            if size <= 0 or r.p + size != end:
                continue                     # exact fit is the discriminator
            return (extension or "bin"), package.data[r.p:r.p + size]
        except (unr.UnrealPackageError, IndexError, struct.error):
            continue
    return None


def load_sounds(package, wanted=None) -> dict:
    """Extract sounds from an open package. Returns ``{name: Sound}``."""
    lookup = {w.lower(): w for w in wanted} if wanted is not None else None
    out = {}
    for export in package.exports:
        if package.class_name(export) not in ("Sound", "Music"):
            continue
        name = package.name(export["name"])
        if lookup is not None:
            asked = lookup.get(name.lower())
            if asked is None:
                continue
            name = asked
        result = _read_sound(package, export)
        if result is None:
            continue
        extension, data = result
        out[name] = Sound(name, getattr(package, "_source_name", ""),
                          data, extension)
    return out


def references(level) -> dict:
    """Sounds a level asks for: ``{package: {sound names}}``.

    Ambient sounds are the bulk of it, but any actor can carry a ``Sound``, and
    ``LevelInfo.Song`` names the music.
    """
    wanted = {}

    def add(raw):
        if not raw:
            return
        text = raw.strip().strip('"')
        if not text or text.lower() == "none":
            return
        # Property values arrive as either "Package.Name" or a bare name.
        package, _, name = text.rpartition(".")
        wanted.setdefault(package, set()).add(name or text)

    for actor in level.actors:
        for key in ("AmbientSound", "Sound", "Song", "EntrySound", "ExitSound",
                    "TouchSound", "UntouchSound", "OpeningSound", "ClosingSound",
                    "MoveAmbientSound"):
            add(actor.props.get(key))
    return wanted


def collect_for_level(level, map_path, extra_dirs=()) -> tuple:
    """Gather every sound a level references. Returns ``(sounds, missing)``."""
    wanted = references(level)
    if not wanted:
        return {}, {}

    available = find_package_files(list(extra_dirs) + [os.path.dirname(map_path)])
    sounds, missing = {}, {}

    # Names without a package have to be searched for.
    unknown = wanted.pop("", set())

    for package_name, names in sorted(wanted.items()):
        path = available.get(package_name.lower())
        if not path:
            missing[package_name] = sorted(names)
            continue
        try:
            package = open_package(path)
            found = load_sounds(package, wanted=names)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            missing[package_name] = sorted(names)
            continue
        sounds.update(found)
        absent = sorted(n for n in names if n not in found)
        if absent:
            missing[package_name] = absent

    outstanding = {n for n in unknown if n not in sounds}

    # Pre-extracted loose files first: they exist precisely because their
    # package is too large to ship, so searching packages for them is wasted.
    loose = find_loose_sounds([os.path.dirname(map_path)])
    for name in sorted(outstanding):
        path = loose.get(name.lower())
        if not path:
            continue
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        extension = os.path.splitext(path)[1].lstrip(".").lower() or "wav"
        sounds[name] = Sound(name, "(bundled)", data, extension)
    outstanding -= set(sounds)

    for path in available.values():
        if not outstanding:
            break
        try:
            package = open_package(path)
            found = load_sounds(package, wanted=outstanding)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            continue
        sounds.update(found)
        outstanding -= set(found)
    if outstanding:
        missing.setdefault("(unknown package)", []).extend(sorted(outstanding))
    return sounds, missing


def export_sounds(sounds: dict, out_dir: str) -> int:
    """Write each sound out under its own name. Returns the count."""
    if not sounds:
        return 0
    os.makedirs(out_dir, exist_ok=True)
    for sound in sounds.values():
        with open(os.path.join(out_dir, sound.filename), "wb") as fh:
            fh.write(sound.data)
    return len(sounds)
