"""Read Unreal Engine 1 vertex meshes — the decorations placed around a level.

Torches, flares, fans, banners and the rest are ``LodMesh`` objects living in
``.u`` script packages, not in the map. A map places an *actor*; the mesh it
draws comes from that actor's class.

``UMesh`` (UE1), after ``UPrimitive``'s properties, bounding box and sphere::

    TLazyArray<FMeshVert>   Verts        packed 32-bit, X:11 Y:11 Z:10 signed
    TLazyArray<FMeshTri>    Tris         empty for a LodMesh
    TArray<FMeshAnimSeq>    AnimSeqs
    TLazyArray<FMeshVertConnect> Connects
    FBox, FSphere                        the UPrimitive bounds again
    TLazyArray<int>         VertLinks
    TArray<UTexture*>       Textures
    TArray<FBox>, TArray<FSphere>
    int VertexCount, FrameCount
    uint32 AndFlags, OrFlags
    FVector Scale, Origin;  FRotator RotOrigin
    int CurPoly, CurVertex
    float TextureLOD                     version 65 only
    TArray<float> TextureLOD             version 66+

then, for ``LodMesh`` specifically::

    TArray<uint16> CollapsePointThus, FaceLevel
    TArray<FMeshFace>  Faces             3 wedge indices + a material index
    TArray<uint16> CollapseWedgeThus
    TArray<FMeshWedge> Wedges            vertex index + a UV byte pair
    TArray<FMeshMaterial> Materials      poly flags + texture index
    TArray<FMeshFace>  SpecialFaces
    int ModelVerts, SpecialVerts
    float MeshScaleMax, LODHysteresis, LODStrength
    int LODMinVerts                      an int, between two floats
    float LODMorph, LODZDisplace
    TArray<uint16> ReMapAnimVerts
    int OldFrameVerts

**TLazyArray** is the detail that makes the rest legible: it writes a 4-byte
*absolute file offset* before the usual count, and that offset is exactly where
the array ends — so every lazy array validates itself as it is read.

Wedge vertex indices are offset by ``SpecialVerts``, and a mesh's vertices are
stored per animation frame; frame 0 is the still pose, which is what a static
decoration needs.
"""

from __future__ import annotations

import os
import struct

from . import unr

# Script packages carrying the game's meshes, searched the same way textures
# and sounds are.
SCRIPT_HINTS = (
    "~/Library/Application Support/Unreal Tournament/System",
    "/Applications/UnrealTournament.app/Contents/MacOS/System",
    "C:/UnrealTournament/System",
)

# Meshes we can read. UE1 also has USkeletalMesh, which is a LodMesh subclass
# with bone data appended; its geometry reads the same way.
MESH_CLASSES = ("LodMesh", "Mesh", "SkeletalMesh")


class Mesh:
    """A decoded mesh: frame-0 vertices, triangles, and per-face materials."""

    def __init__(self, name, package, verts, faces, wedges, materials,
                 textures, scale, origin, rot_origin):
        self.name = name
        self.package = package
        self.verts = verts              # [(x, y, z)] in mesh units
        self.faces = faces              # [(w0, w1, w2, material index)]
        self.wedges = wedges            # [(vertex index, u, v)]
        self.materials = materials      # [(poly flags, texture index)]
        self.textures = textures        # [texture name]
        self.scale = scale
        self.origin = origin
        self.rot_origin = rot_origin

    @property
    def triangle_count(self) -> int:
        return len(self.faces)

    def texture_for(self, material_index: int) -> str:
        if not (0 <= material_index < len(self.materials)):
            return ""
        index = self.materials[material_index][1]
        return self.textures[index] if 0 <= index < len(self.textures) else ""

    def __repr__(self):
        return (f"Mesh({self.package}.{self.name} "
                f"{len(self.verts)}v {len(self.faces)}tri "
                f"{len(self.textures)}tex)")


def _signed(value, bits):
    limit = 1 << bits
    return value - limit if value >= (limit >> 1) else value


def unpack_vertex(raw):
    """``FMeshVert``: one 32-bit word holding X:11, Y:11, Z:10, all signed."""
    return (_signed(raw & 0x7FF, 11),
            _signed((raw >> 11) & 0x7FF, 11),
            _signed((raw >> 22) & 0x3FF, 10))


# NOTE: never write `r.p += r.index() * N`. Augmented assignment loads r.p
# *before* evaluating the right-hand side, so the bytes consumed by reading the
# count are silently discarded. Read the count into a name first.


def _lazy(pkg, r):
    """A ``TLazyArray`` header: an end offset, then the element count.

    The offset is returned so callers can assert the array landed where the
    file says it should — a free integrity check on every mesh read.
    """
    end_offset = struct.unpack_from("<i", pkg.data, r.p)[0]
    r.p += 4
    return end_offset, r.index()


def parse(pkg, export) -> Mesh:
    """Decode one mesh export. Raises :class:`unr.UnrealPackageError` on a
    layout mismatch rather than returning something plausible but wrong."""
    end = export["offset"] + export["size"]
    r = pkg._body(export)
    pkg._skip_properties(r, end)
    r.vec(); r.vec(); r.u8(); r.vec(); r.f32()          # UPrimitive bounds

    skip, count = _lazy(pkg, r)
    raw = struct.unpack_from(f"<{count}I", pkg.data, r.p)
    r.p += count * 4
    all_verts = [unpack_vertex(v) for v in raw]
    if r.p != skip:
        raise unr.UnrealPackageError("mesh vertex array did not end where declared")

    skip, _ = _lazy(pkg, r)                             # Tris, empty for LodMesh
    r.p = skip

    for _ in range(r.index()):                          # AnimSeqs
        r.index()                                       # Name
        r.index()                                       # Group — one name in UE1
        r.i32(); r.i32()                                # StartFrame, NumFrames
        for _ in range(r.index()):                      # Notifys
            r.f32(); r.index()
        r.f32()                                         # Rate, after the notifys

    skip, _ = _lazy(pkg, r); r.p = skip                 # Connects
    r.p += 25 + 16                                      # bounds, written again
    skip, _ = _lazy(pkg, r); r.p = skip                 # VertLinks

    # Read the count into a name first: inside a comprehension the reader
    # advances in an order that is easy to get subtly wrong.
    texture_count = r.index()
    textures = [pkg.object_name(r.index()) or "" for _ in range(texture_count)]
    box_count = r.index(); r.p += box_count * 25         # BoundingBoxes
    sphere_count = r.index(); r.p += sphere_count * 16   # BoundingSpheres

    frame_verts = r.i32(); r.i32()                      # VertexCount, FrameCount
    r.u32(); r.u32()                                    # AndFlags, OrFlags
    scale = r.vec(); origin = r.vec()
    rot_origin = (r.i32(), r.i32(), r.i32())
    r.u32(); r.u32()                                    # CurPoly, CurVertex

    if pkg.version == 65:
        r.f32()                                         # a single TextureLOD
    elif pkg.version >= 66:
        lod_count = r.index()
        r.p += lod_count * 4                            # TextureLOD per texture

    faces, wedges, materials = [], [], []
    if pkg.class_name(export) != "Mesh":
        n = r.index(); r.p += n * 2                     # CollapsePointThus
        n = r.index(); r.p += n * 2                     # FaceLevel
        for _ in range(r.index()):                      # Faces
            a, b, c, material = struct.unpack_from("<4H", pkg.data, r.p)
            r.p += 8
            faces.append((a, b, c, material))
        n = r.index(); r.p += n * 2                     # CollapseWedgeThus
        for _ in range(r.index()):                      # Wedges
            vertex, u, v = struct.unpack_from("<HBB", pkg.data, r.p)
            r.p += 4
            wedges.append((vertex, u, v))
        for _ in range(r.index()):                      # Materials
            flags, texture = struct.unpack_from("<Ii", pkg.data, r.p)
            r.p += 8
            materials.append((flags, texture))
        n = r.index(); r.p += n * 8                     # SpecialFaces
        r.i32()                                         # ModelVerts
        special_verts = r.i32()
        r.f32(); r.f32(); r.f32()                       # ScaleMax, Hysteresis, Strength
        r.i32()                                         # LODMinVerts — an int
        r.f32(); r.f32()                                # LODMorph, LODZDisplace
        n = r.index(); r.p += n * 2                     # ReMapAnimVerts
        r.i32()                                         # OldFrameVerts
        # Wedges index past the special verts.
        wedges = [(v + special_verts, u, t) for v, u, t in wedges]

    if r.p != end:
        raise unr.UnrealPackageError(
            f"mesh ended at {r.p:#x}, object ends {end:#x}")

    # Only the still pose is needed for a static decoration.
    verts = all_verts[:frame_verts] if frame_verts else all_verts
    return Mesh(pkg.name(export["name"]), getattr(pkg, "_source_name", ""),
                verts, faces, wedges, materials, textures,
                scale, origin, rot_origin)


def find_script_packages(extra_dirs=()) -> list:
    """Paths of ``.u`` script packages, which is where meshes live."""
    import glob, os as _os, sys as _sys
    here = _os.path.dirname(_os.path.abspath(__file__))
    meipass = getattr(_sys, "_MEIPASS", "")
    roots = list(extra_dirs)
    roots += [_os.path.join(here, "scripts")]
    if meipass:
        roots.append(_os.path.join(meipass, "unreal2unity", "scripts"))
    roots += [_os.path.expanduser(p) for p in SCRIPT_HINTS]
    found, seen = [], set()
    for root in roots:
        if not root or not _os.path.isdir(root):
            continue
        for path in sorted(glob.glob(_os.path.join(root, "*.u"))):
            key = _os.path.basename(path).lower()
            if key not in seen:
                seen.add(key)
                found.append(path)
    return found


def collect_for_level(level, map_path, extra_dirs=()) -> tuple:
    """Resolve the meshes a level's actors draw.

    Returns ``(class_meshes, meshes)`` — the class-to-mesh mapping and the
    decoded meshes keyed by name. Empty when no script packages are available,
    which simply means decorations stay as markers.
    """
    from . import classes as classes_module
    from . import texture as texture_module

    paths = find_script_packages(list(extra_dirs) + [os.path.dirname(map_path)])
    if not paths:
        return {}, {}

    wanted_classes = {a.cls for a in level.actors}
    packages = []
    for path in paths:
        try:
            packages.append(texture_module.open_package(path))
        except (unr.UnrealPackageError, OSError, IndexError, struct.error):
            continue

    class_meshes = classes_module.find_actor_meshes(packages, wanted_classes)
    if not class_meshes:
        return {}, {}

    by_package = {}
    for info in class_meshes.values():
        by_package.setdefault(info["package"], set()).add(info["mesh"])

    meshes = {}
    for pkg in packages:
        names = by_package.get(getattr(pkg, "_source_name", ""))
        if not names:
            continue
        meshes.update(load_meshes(pkg, wanted=names))
    return class_meshes, meshes


def load_meshes(pkg, wanted=None) -> dict:
    """Decode meshes from an open package. Returns ``{name: Mesh}``."""
    lookup = {w.lower(): w for w in wanted} if wanted is not None else None
    out = {}
    for export in pkg.exports:
        if pkg.class_name(export) not in MESH_CLASSES:
            continue
        name = pkg.name(export["name"])
        if lookup is not None:
            asked = lookup.get(name.lower())
            if asked is None:
                continue
            name = asked
        try:
            out[name] = parse(pkg, export)
        except (unr.UnrealPackageError, IndexError, struct.error,
                ValueError, OverflowError):
            continue
    return out
