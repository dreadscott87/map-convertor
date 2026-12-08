"""Decode Unreal Engine 1 textures to PNG, and find the packages holding them.

UE1 stores a texture as an 8-bit **paletted** mipmap chain plus a separate
``UPalette`` object of 256 RGBA entries. A map does not usually contain its
own textures: it references them by name into external ``.utx`` packages
(``UTtech1``, ``ShaneChurch``, …), which are the same container format this
module's :class:`~unreal2unity.unr.Package` already reads.

``UTexture`` serial layout, after the tagged properties::

    u8    MipCount
    per mip:
      u32   WidthOffset      (package version >= 63 only; end of this mip's data)
      INDEX DataSize
      u8    Data[DataSize]   palette indices, USize * VSize of them
      u32   USize, VSize
      u8    UBits, VBits

``UPalette`` is ``INDEX Count`` followed by ``Count`` RGBA quads.

PNG is written with :mod:`zlib` only, so the package stays dependency-free.
"""

from __future__ import annotations

import glob
import os
import struct
import sys
import zlib

from . import procedural, unr

# Where UT99 keeps its texture packages on macOS, plus the usual Windows/Linux
# install roots. Searched in order; the first hit for a package name wins.
_INSTALL_HINTS = (
    "~/Library/Application Support/Unreal Tournament/Textures",
    "/Applications/UnrealTournament.app/Contents/MacOS/Textures",
    "~/.utpg/Textures",
    "C:/UnrealTournament/Textures",
)

# Script packages (.u) are the same container format and carry textures too —
# Engine, Botpack and UnrealShare hold the built-in ones that maps reference.
_SCRIPT_HINTS = (
    "~/Library/Application Support/Unreal Tournament/System",
    "/Applications/UnrealTournament.app/Contents/MacOS/System",
    "C:/UnrealTournament/System",
)

def _bundled_dirs():
    """Texture packages shipped with the converter, if any.

    Checked before any installed copy of UT99, so a ``.dmg`` that carries its
    own library works on a machine with no UT99 at all. The ``sys._MEIPASS``
    entry covers the frozen app, where data files live beside the bundle rather
    than next to this source file.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    meipass = getattr(sys, "_MEIPASS", "")
    return [
        os.path.join(here, "textures"),
        os.path.join(meipass, "unreal2unity", "textures") if meipass else "",
        os.path.join(meipass, "textures") if meipass else "",
    ]


class Texture:
    """A decoded texture: RGBA pixels plus the size the UV maths needs.

    ``frames`` holds extra animation frames (procedural textures only);
    ``rgba`` is always frame 0. ``approximate`` marks pixels that were
    *simulated* rather than extracted, so they are never mistaken for data
    actually present in the package.
    """

    def __init__(self, name, package, width, height, rgba, masked=False,
                 frames=(), approximate=False, source_class=""):
        self.name = name
        self.package = package
        self.width = width
        self.height = height
        self.rgba = rgba
        self.masked = masked
        self.frames = list(frames)
        self.approximate = approximate
        self.source_class = source_class

    @property
    def animated(self) -> bool:
        return len(self.frames) > 1

    def __repr__(self):
        extra = " masked" if self.masked else ""
        if self.approximate:
            extra += " approximate"
        if self.animated:
            extra += f" x{len(self.frames)}frames"
        return (f"Texture({self.package}.{self.name} "
                f"{self.width}x{self.height}{extra})")


def write_png(path: str, width: int, height: int, rgba: bytes) -> None:
    """Write 8-bit RGBA pixels as a PNG (stdlib only)."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)                       # filter type 0 (None)
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)))
        fh.write(chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
        fh.write(chunk(b"IEND", b""))


def _read_palette(pkg, export):
    r = pkg._body(export)
    end = export["offset"] + export["size"]
    pkg._skip_properties(r, end)
    count = r.index()
    if not (0 < count <= 4096):
        raise unr.UnrealPackageError(f"implausible palette size {count}")
    return [(r.u8(), r.u8(), r.u8(), r.u8()) for _ in range(count)]


def _read_top_mip(pkg, export):
    """Return ``(width, height, indices)`` for a texture's largest mip."""
    r = pkg._body(export)
    end = export["offset"] + export["size"]
    pkg._skip_properties(r, end)
    mip_count = r.u8()
    if not (0 < mip_count <= 32):
        raise unr.UnrealPackageError(f"implausible mip count {mip_count}")
    if pkg.version >= 63:
        r.u32()                             # WidthOffset
    size = r.index()
    if size < 0 or r.p + size > end:
        raise unr.UnrealPackageError("mip data runs past the object")
    data = pkg.data[r.p:r.p + size]
    r.p += size
    width, height = r.u32(), r.u32()
    if width * height != len(data):
        raise unr.UnrealPackageError(
            f"mip is {width}x{height} but carries {len(data)} bytes "
            "(only 8-bit paletted textures are supported)")
    return width, height, data


def load_textures(package, wanted=None, frames=1, pending=None) -> dict:
    """Decode textures from an open :class:`~unreal2unity.unr.Package`.

    ``wanted`` optionally restricts the work to a set of texture names.
    Returns ``{name: Texture}``. Textures whose format is not 8-bit paletted
    are skipped rather than raising — a map may legitimately reference one.

    Procedural textures are handled too: fire and waves are simulated from
    their palette and parameters, while water and ice record the bitmap they
    animate into ``pending`` (a dict) for the caller to fetch, since it usually
    lives in a different package.
    """
    palettes = {}
    out = {}
    # Maps and packages disagree on case (Woodf3 vs WOODf3), so match loosely
    # but keep the name the map used, since materials are keyed on it.
    lookup = {w.lower(): w for w in wanted} if wanted is not None else None
    for index, export in enumerate(package.exports):
        class_name = package.class_name(export)
        if class_name != "Texture" and not procedural.is_procedural(class_name):
            continue
        name = package.name(export["name"])
        if lookup is not None:
            asked = lookup.get(name.lower())
            if asked is None:
                continue
            name = asked
        try:
            props = package.properties(export)
        except (unr.UnrealPackageError, IndexError, struct.error):
            continue

        def first(key, default=None):
            entries = props.get(key)
            return entries[0][0] if entries else default

        # Runtime canvases have nothing to read and often no usable palette.
        if class_name in procedural.SCRIPTED:
            width = int(_as_number(first("USize"), 0))
            height = int(_as_number(first("VSize"), 0))
            if width > 0 and height > 0:
                out[name] = Texture(
                    name, package_name(package), width, height,
                    procedural.render_placeholder(width, height),
                    approximate=True, source_class=class_name)
            continue

        # Water and ice are handled before any palette lookup: they carry no
        # pixels of their own, and their palette is often an import into
        # another package, which the export-only resolution below would reject.
        if class_name in procedural.SOURCE_BACKED:
            source = procedural.source_reference(props)
            if pending is not None and source:
                pending[name] = {
                    "package": package.root_package(source) or package_name(package),
                    "texture": package.object_name(source),
                    "class": class_name,
                }
            continue

        palette_ref = first("Palette")
        if palette_ref is None:
            continue
        # Resolve by reference: palette *names* repeat within a package.
        ref = int(palette_ref)
        if not (0 < ref <= len(package.exports)):
            continue
        if ref not in palettes:
            try:
                palettes[ref] = _read_palette(package, package.exports[ref - 1])
            except (unr.UnrealPackageError, IndexError, struct.error):
                palettes[ref] = None
        palette = palettes[ref]
        if not palette:
            continue

        if procedural.is_procedural(class_name):
            width = int(_as_number(first("USize"), 0))
            height = int(_as_number(first("VSize"), 0))
            simulated = procedural.render(class_name, props, palette,
                                          width, height, frames=frames, name=name)
            if not simulated:
                continue
            out[name] = Texture(name, package_name(package), width, height,
                                simulated[0], masked=bool(first("bMasked", False)),
                                frames=simulated, approximate=True,
                                source_class=class_name)
            continue

        try:
            width, height, indices = _read_top_mip(package, export)
        except (unr.UnrealPackageError, IndexError, struct.error):
            continue

        masked = bool(first("bMasked", False))
        rgba = bytearray(width * height * 4)
        for i, idx in enumerate(indices):
            if idx < len(palette):
                r, g, b, _ = palette[idx]
            else:
                r = g = b = 0
            rgba[i * 4:i * 4 + 4] = bytes((r, g, b, 0 if (masked and idx == 0) else 255))
        out[name] = Texture(name, package_name(package), width, height,
                            bytes(rgba), masked)
    return out


def _as_number(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def package_name(package) -> str:
    return getattr(package, "_source_name", "")


def find_package_files(extra_dirs=()) -> dict:
    """Map lowercase package name -> path, across every known texture location.

    ``.utx`` libraries first, then ``.u`` script packages: those also contain
    textures (``Engine``, ``Botpack``, ``UnrealShare`` hold the built-ins that
    maps reference), and are the same container format.
    """
    found = {}
    roots = list(extra_dirs) + _bundled_dirs() + [os.path.expanduser(p) for p in _INSTALL_HINTS]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for path in sorted(glob.glob(os.path.join(root, "*.utx"))):
            found.setdefault(os.path.basename(path)[:-4].lower(), path)
    for root in [os.path.expanduser(p) for p in _SCRIPT_HINTS]:
        if not os.path.isdir(root):
            continue
        for path in sorted(glob.glob(os.path.join(root, "*.u"))):
            found.setdefault(os.path.basename(path)[:-2].lower(), path)
    return found


def open_package(path: str):
    with open(path, "rb") as fh:
        package = unr.Package(fh.read())
    package._source_name = os.path.basename(path)[:-4]
    return package


def _search_by_name(available: dict, names, found: dict) -> None:
    """Last resort: scan every package for textures matching bare names.

    ``.t3d`` exports record a texture's name but not the package it came from,
    so there is nothing to look up. Scanning is affordable because it stops as
    soon as every wanted name is accounted for.
    """
    outstanding = set(names)
    for path in available.values():
        if not outstanding:
            return
        try:
            package = open_package(path)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            continue
        present = {package.name(e["name"]) for e in package.exports
                   if package.class_name(e) == "Texture"}
        overlap = outstanding & present
        if not overlap:
            continue
        try:
            for name, tex in load_textures(package, wanted=overlap).items():
                found.setdefault(name, tex)
                outstanding.discard(name)
        except (unr.UnrealPackageError, IndexError, struct.error):
            continue


def collect_for_level(level, map_path, extra_dirs=(), frames=1) -> tuple:
    """Gather every texture a level's brushwork uses.

    Returns ``(textures, missing)`` where ``textures`` is ``{name: Texture}``
    and ``missing`` is ``{package_name: [texture names]}`` for anything that
    could not be located — reported rather than silently dropped.
    """
    needed = {}
    for actor in level.by_class("Brush"):
        for poly in actor.polygons:
            if poly.texture:
                needed.setdefault(poly.texture_package, set()).add(poly.texture)
    pending = {}

    available = find_package_files(list(extra_dirs) + [os.path.dirname(map_path)])
    textures, missing = {}, {}

    unknown_package = set()
    for pkg_name, names in sorted(needed.items()):
        if not pkg_name:
            # No package recorded: either a .t3d source (which does not record
            # one) or a texture embedded in the map itself. Resolved by name
            # below, once the packages we *can* place have been read.
            unknown_package |= set(names)
            continue
        path = available.get(pkg_name.lower())
        if not path:
            missing[pkg_name] = sorted(names)
            continue
        try:
            package = open_package(path)
            found = load_textures(package, wanted=names, frames=frames,
                                  pending=pending)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            missing[pkg_name] = sorted(names)
            continue
        for name, tex in found.items():
            textures.setdefault(name, tex)
        absent = sorted(n for n in names if n not in found)
        if absent:
            missing[pkg_name] = absent

    # Textures stored inside the map package itself.
    try:
        own = open_package(map_path)
    except (unr.UnrealPackageError, OSError):
        own = None
    if own is not None:
        embedded = needed.get("", set()) | {
            n for names in needed.values() for n in names if n not in textures}
        if embedded:
            for name, tex in load_textures(own, wanted=embedded,
                                           frames=frames, pending=pending).items():
                textures.setdefault(name, tex)
                for pkg_name, absent in list(missing.items()):
                    if name in absent:
                        absent.remove(name)
                        if not absent:
                            del missing[pkg_name]

    outstanding = {n for n in unknown_package if n not in textures}
    if outstanding:
        _search_by_name(available, outstanding, textures)
        still_absent = sorted(n for n in outstanding if n not in textures)
        if still_absent:
            missing.setdefault("(unknown package)", []).extend(still_absent)

    _resolve_sources(pending, available, textures, missing, frames)
    return textures, missing


def _resolve_sources(pending, available, textures, missing, frames=1):
    """Fetch the bitmaps that water/ice textures animate.

    A ``WetTexture`` stores no pixels but names the texture it ripples over, so
    the real appearance is that source. It normally lives in a different
    package, hence a second pass once the directly-referenced ones are read.
    The result is stored under the *procedural* texture's name, because that is
    what the map's surfaces reference.
    """
    if not pending:
        return
    by_package = {}
    for proc_name, info in pending.items():
        if proc_name in textures or not info.get("texture"):
            continue
        by_package.setdefault((info["package"] or "").lower(), []).append(
            (proc_name, info))

    for pkg_key, entries in by_package.items():
        path = available.get(pkg_key)
        if not path:
            continue
        try:
            package = open_package(path)
            found = load_textures(package, wanted={i["texture"] for _, i in entries},
                                  frames=frames)
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            continue
        for proc_name, info in entries:
            source = found.get(info["texture"])
            if source is None:
                continue
            # Same pixels, but named and reported as the surface's texture.
            textures[proc_name] = Texture(
                proc_name, source.package, source.width, source.height,
                source.rgba, masked=source.masked, frames=source.frames,
                approximate=False, source_class=info["class"])
            for pkg_name, absent in list(missing.items()):
                if proc_name in absent:
                    absent.remove(proc_name)
                    if not absent:
                        del missing[pkg_name]


def export_textures(textures: dict, out_dir: str) -> int:
    """Write every texture as ``<out_dir>/<name>.png``. Returns the count.

    Animated textures also get ``<name>_f1.png``, ``_f2.png`` and so on. They
    are separate images rather than one atlas because Unreal UVs routinely run
    past 0..1 to tile a texture, and an atlas would need a UV scale that breaks
    exactly that.
    """
    os.makedirs(out_dir, exist_ok=True)
    for name, tex in sorted(textures.items()):
        write_png(os.path.join(out_dir, f"{name}.png"),
                  tex.width, tex.height, tex.rgba)
        for index, frame in enumerate(tex.frames[1:], start=1):
            write_png(os.path.join(out_dir, f"{name}_f{index}.png"),
                      tex.width, tex.height, frame)
    return len(textures)


def animation_manifest(textures: dict, fps: float = 12.0) -> list:
    """Describe animated textures for the Unity importer."""
    out = []
    for name, tex in sorted(textures.items()):
        if not tex.animated:
            continue
        frames = [f"{name}.png"] + [f"{name}_f{i}.png"
                                    for i in range(1, len(tex.frames))]
        out.append({"name": name, "frames": frames, "fps": fps,
                    "approximate": tex.approximate,
                    "source_class": tex.source_class})
    return out
