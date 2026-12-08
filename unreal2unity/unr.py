"""Reader for raw Unreal Engine 1 (UT99) ``.unr`` map packages.

This is the "drag any map in" path: it reads a shipped ``.unr`` binary package
directly, with no UnrealEd ``Export as .t3d`` step in between.

By design it produces the **exact same** :class:`~unreal2unity.t3d.Level` /
:class:`~unreal2unity.t3d.Actor` / :class:`~unreal2unity.t3d.Polygon` objects
that :mod:`unreal2unity.t3d` produces, so :mod:`~unreal2unity.convert`,
:mod:`~unreal2unity.emit`, the CLI and the Unity importer all work unchanged.
Concretely, decoded property values are formatted back into the same textual
syntax ``.t3d`` uses (``Location=(X=..,Y=..,Z=..)``), because ``Actor.props``
holds raw right-hand-side strings and ``Actor.vec()``/``rotator()``/``num()``
parse them.

Package layout (UE1, package version 61-69; UT99 ships version 68)::

    header
      u32   magic 0x9E2A83C1
      u16   package version, u16 licensee version
      u32   package flags
      u32   name count,   u32 name offset
      u32   export count, u32 export offset
      u32   import count, u32 import offset
      ver<68: u32 heritage count, u32 heritage offset
      ver>=68: 16-byte GUID, u32 generation count, generations[]
    name table    -> compact-length string (NUL-terminated) + u32 flags
    object data   -> per-export serial blobs
    import table
    export table

**FCompactIndex.** Every table and most in-object references use Unreal's
variable-length signed index. On the *first* byte, ``0x80`` is the **sign** and
``0x40`` is the **continue** flag; on continuation bytes ``0x80`` is continue
and the low 7 bits are value, at shifts 6, 13, 20, 27. Getting those two
first-byte bits the wrong way round still round-trips any value where both are
set (e.g. ``-148 == d4 02``), so it is worth stating explicitly.
"""

from __future__ import annotations

import struct

from .t3d import Actor, Level, MapFormatError, Polygon

MAGIC = 0x9E2A83C1

# Object flag: the serial blob starts with an FStateFrame before its properties.
RF_HAS_STACK = 0x02000000

# Tagged-property type codes (UE1 serialised form).
PT_BYTE, PT_INT, PT_BOOL, PT_FLOAT = 1, 2, 3, 4
PT_OBJECT, PT_NAME, PT_STRING, PT_CLASS = 5, 6, 7, 8
PT_ARRAY, PT_STRUCT, PT_VECTOR, PT_ROTATOR = 9, 10, 11, 12
PT_STR, PT_MAP, PT_FIXED_ARRAY = 13, 14, 15

# Size descriptors 0..4 are literal byte counts; 5/6/7 mean "read a u8/u16/u32".
_SIZE_TABLE = (1, 2, 4, 12, 16)

# UPrimitive tail: FBox (2 vectors + validity byte) then FSphere (vector + radius).
_BOUNDS_BYTES = 25 + 16

# In a brush UModel the arrays between the bounds and the Polys reference are
# all empty, occupying a fixed 13 bytes. Verified across every brush model in
# the reference package (435/435 resolve to a distinct Polys object).
_MODEL_POLYS_SKIP = 13


class UnrealPackageError(MapFormatError):
    """Raised when a file is not a readable UE1 package."""


class ObjectRef(int):
    """An object-table reference that renders as its resolved name.

    Property values need to be two things at once: a *name* for the textual
    ``.t3d``-style form that :class:`~unreal2unity.t3d.Actor` accessors parse,
    and the underlying *index* for anything that must follow the reference.
    Names are not unique within a package — ``UTtech1.utx`` holds four distinct
    palettes all called ``Palette1`` — so resolving by name silently picks the
    wrong object. Keeping the int lets callers follow the edge exactly.
    """

    def __new__(cls, ref: int, name):
        obj = int.__new__(cls, ref)
        obj.name = name or ""
        return obj

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"ObjectRef({int(self)}, {self.name!r})"


class _Reader:
    """Little-endian cursor over the package bytes."""

    __slots__ = ("b", "p")

    def __init__(self, buf: bytes, pos: int = 0):
        self.b = buf
        self.p = pos

    def index(self) -> int:
        """Read an ``FCompactIndex`` (see module docstring)."""
        b = self.b[self.p]
        self.p += 1
        negative = b & 0x80
        value = b & 0x3F
        if b & 0x40:
            shift = 6
            while True:
                c = self.b[self.p]
                self.p += 1
                value |= (c & 0x7F) << shift
                shift += 7
                if not (c & 0x80):
                    break
        return -value if negative else value

    def u8(self) -> int:
        v = self.b[self.p]
        self.p += 1
        return v

    def _unpack(self, fmt: str, size: int):
        v, = struct.unpack_from(fmt, self.b, self.p)
        self.p += size
        return v

    def u16(self) -> int:
        return self._unpack("<H", 2)

    def i16(self) -> int:
        return self._unpack("<h", 2)

    def u32(self) -> int:
        return self._unpack("<I", 4)

    def i32(self) -> int:
        return self._unpack("<i", 4)

    def i64(self) -> int:
        return self._unpack("<q", 8)

    def f32(self) -> float:
        return self._unpack("<f", 4)

    def vec(self):
        return (self.f32(), self.f32(), self.f32())

    def sized_string(self) -> str:
        """Compact-length, NUL-terminated string."""
        n = self.index()
        s = self.b[self.p:self.p + max(0, n - 1)].decode("latin-1")
        self.p += n
        return s

    def cstring(self) -> str:
        """Bare NUL-terminated string, with no length prefix."""
        end = self.b.index(b"\0", self.p)
        s = self.b[self.p:end].decode("latin-1")
        self.p = end + 1
        return s


def _fmt_float(v: float) -> str:
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


def _fmt_vector(v) -> str:
    return f"(X={_fmt_float(v[0])},Y={_fmt_float(v[1])},Z={_fmt_float(v[2])})"


def _fmt_rotator(r) -> str:
    return f"(Pitch={r[0]},Yaw={r[1]},Roll={r[2]})"


def _fmt_scale(s) -> str:
    vec, sheer_rate, sheer_axis = s
    return (f"(Scale={_fmt_vector(vec)},SheerRate={_fmt_float(sheer_rate)},"
            f"SheerAxis={sheer_axis})")


class Package:
    """A parsed UE1 package: name/import/export tables plus object access."""

    def __init__(self, data: bytes):
        self.data = data
        self._read_header()
        self._read_names()
        self._read_imports()
        self._read_exports()

    # ---- tables ---------------------------------------------------------
    def _read_header(self) -> None:
        d = self.data
        if len(d) < 40:
            raise UnrealPackageError("file too short to be an Unreal package")
        magic, = struct.unpack_from("<I", d, 0)
        if magic != MAGIC:
            raise UnrealPackageError(
                f"bad magic {magic:#010x} (expected {MAGIC:#010x}) — not a .unr package"
            )
        self.version, self.licensee = struct.unpack_from("<HH", d, 4)
        (self.flags, self.name_count, self.name_offset, self.export_count,
         self.export_offset, self.import_count,
         self.import_offset) = struct.unpack_from("<7I", d, 8)
        if self.version < 60 or self.version > 69:
            engine = "Unreal Engine 2+" if self.version > 69 else "a pre-release UE1"
            raise UnrealPackageError(
                f"this is an {engine} package (version {self.version}); only UE1 / "
                "UT99 packages (versions 60-69) can be read directly. Export the "
                "level to .t3d from its own editor and convert that instead."
            )
        for label, off in (("name", self.name_offset),
                           ("import", self.import_offset),
                           ("export", self.export_offset)):
            if not (0 < off < len(d)):
                raise UnrealPackageError(f"{label} table offset {off:#x} outside file")

    def _read_names(self) -> None:
        # Packages older than version 64 write each name as a bare
        # NUL-terminated string; from 64 on it gains a compact length prefix.
        # Plenty of UT99's shipped .utx libraries are still v61/v63.
        read = _Reader.sized_string if self.version >= 64 else _Reader.cstring
        r = _Reader(self.data, self.name_offset)
        names = []
        for _ in range(self.name_count):
            names.append(read(r))
            r.u32()                      # per-name object flags
        self.names = names

    def _read_imports(self) -> None:
        r = _Reader(self.data, self.import_offset)
        out = []
        for _ in range(self.import_count):
            class_package = r.index()
            class_name = r.index()
            package_index = r.i32()
            object_name = r.index()
            out.append({"class_package": class_package, "class_name": class_name,
                        "outer": package_index, "name": object_name})
        self.imports = out

    def _read_exports(self) -> None:
        r = _Reader(self.data, self.export_offset)
        out = []
        for _ in range(self.export_count):
            class_index = r.index()
            super_index = r.index()
            outer = r.i32()
            name = r.index()
            flags = r.u32()
            size = r.index()
            offset = r.index() if size > 0 else 0
            out.append({"class": class_index, "super": super_index, "outer": outer,
                        "name": name, "flags": flags, "size": size, "offset": offset})
        self.exports = out

    # ---- lookups --------------------------------------------------------
    def name(self, i: int) -> str:
        return self.names[i] if 0 <= i < len(self.names) else f"<name {i}>"

    def object_name(self, ref: int):
        """Resolve an object reference: >0 export, <0 import, 0 null."""
        if ref > 0 and ref <= len(self.exports):
            return self.name(self.exports[ref - 1]["name"])
        if ref < 0 and -ref <= len(self.imports):
            return self.name(self.imports[-ref - 1]["name"])
        return None

    def class_name(self, export) -> str:
        return self.object_name(export["class"]) or "Class"

    def root_package(self, ref: int) -> str:
        """Root package name for an *imported* object reference.

        Imports nest ``Package.Group.Object`` (``UTtech1.Floor.BrownFloor``),
        so the immediate Outer of a texture is usually its group, not the file
        it lives in. Walk to the top to find the ``.utx`` that holds it.
        Returns ``""`` for exports, which live in this package already.
        """
        if ref >= 0:
            return ""
        entry = self.imports[-ref - 1]
        for _ in range(16):                    # bounded: guards a cyclic Outer
            outer = entry["outer"]
            if outer >= 0:
                break
            entry = self.imports[-outer - 1]
        return self.name(entry["name"])

    # ---- object bodies --------------------------------------------------
    def _body(self, export) -> _Reader:
        """Cursor positioned at an object's tagged properties."""
        r = _Reader(self.data, export["offset"])
        if export["flags"] & RF_HAS_STACK:
            node = r.index()
            r.index()                    # StateNode
            r.i64()                      # ProbeMask
            r.i32()                      # LatentAction
            if node != 0:
                r.index()                # Offset into the node's bytecode
        return r

    def properties(self, export) -> dict:
        """Decode an object's tagged property list.

        Returns ``{name: (value, array_index)}`` with values already converted
        to Python types (floats, ints, strings, tuples).
        """
        r = self._body(export)
        end = export["offset"] + export["size"]
        props = {}
        while r.p < end:
            name_index = r.index()
            if not (0 <= name_index < len(self.names)):
                raise UnrealPackageError(
                    f"invalid property name index {name_index} at {r.p:#x}")
            pname = self.name(name_index)
            if pname == "None":
                break

            info = r.u8()
            ptype = info & 0x0F
            size_desc = (info >> 4) & 0x07
            is_array = info & 0x80

            struct_name = None
            if ptype == PT_STRUCT:
                struct_name = self.name(r.index())

            if size_desc < 5:
                size = _SIZE_TABLE[size_desc]
            elif size_desc == 5:
                size = r.u8()
            elif size_desc == 6:
                size = r.u16()
            else:
                size = r.u32()

            # Booleans carry their value in the high bit; that bit only means
            # "array element" for every other type.
            array_index = 0
            if is_array and ptype != PT_BOOL:
                b = r.u8()
                if (b & 0x80) == 0:
                    array_index = b
                elif (b & 0xC0) == 0x80:
                    array_index = ((b & 0x7F) << 8) | r.u8()
                else:
                    array_index = ((b & 0x3F) << 24) | (r.u8() << 16) | (r.u8() << 8) | r.u8()

            start = r.p
            value = self._read_value(r, ptype, struct_name, size, bool(is_array))
            if ptype != PT_BOOL:
                r.p = start + size       # stay in step regardless of type coverage

            props.setdefault(pname, []).append((value, array_index))
        return props

    def _read_value(self, r: _Reader, ptype, struct_name, size, is_array):
        if ptype == PT_BOOL:
            return is_array
        if ptype == PT_BYTE:
            return r.u8()
        if ptype == PT_INT:
            return r.i32()
        if ptype == PT_FLOAT:
            return r.f32()
        if ptype in (PT_OBJECT, PT_CLASS):
            ref = r.index()
            return ObjectRef(ref, self.object_name(ref))
        if ptype == PT_NAME:
            return self.name(r.index())
        if ptype == PT_STR:
            return r.sized_string()
        if ptype == PT_STRING:
            return r.b[r.p:r.p + size].split(b"\0")[0].decode("latin-1")
        if ptype == PT_VECTOR:
            return r.vec()
        if ptype == PT_ROTATOR:
            return (r.i32(), r.i32(), r.i32())
        if ptype == PT_STRUCT:
            if struct_name == "Vector" and size == 12:
                return r.vec()
            if struct_name == "Rotator" and size == 12:
                return (r.i32(), r.i32(), r.i32())
            if struct_name == "Scale" and size >= 17:
                return (r.vec(), r.f32(), r.u8())
            if struct_name == "Color" and size == 4:
                return (r.u8(), r.u8(), r.u8(), r.u8())
        return None                       # unmodelled type; caller skips `size`

    # ---- brush geometry -------------------------------------------------
    def model_polys_ref(self, model_export):
        """Object reference to a UModel's ``Polys``, or ``None``.

        A UModel is ``UPrimitive`` (properties + bounding box + bounding
        sphere) followed by its BSP arrays, then the ``Polys`` reference. When
        every array is empty — a plain brush — those arrays occupy a fixed 13
        bytes and the reference can be read directly.

        Movers and the level model carry *populated* arrays, so the shortcut
        lands on nothing; those are walked properly instead. Doing so is what
        makes a mover's door and lift geometry recoverable at all.
        """
        end = model_export["offset"] + model_export["size"]
        try:
            r = self._body(model_export)
            self._skip_properties(r, end)
            r.p += _BOUNDS_BYTES + _MODEL_POLYS_SKIP
            if r.p < end:
                ref = r.index()
                if self._is_polys(ref):
                    return ref
        except (IndexError, struct.error, UnrealPackageError):
            pass

        from . import bsp as bsp_module
        try:
            ref = bsp_module.parse(self, model_export).polys_ref
        except (IndexError, struct.error, UnrealPackageError, ValueError):
            return None
        return ref if self._is_polys(ref) else None

    def _is_polys(self, ref) -> bool:
        return bool(ref) and 0 < ref <= len(self.exports) and \
            self.class_name(self.exports[ref - 1]) == "Polys"

    def _skip_properties(self, r: _Reader, end: int) -> None:
        saved = r.p
        r.p = saved
        # Re-walk the property list purely to advance the cursor.
        while r.p < end:
            name_index = r.index()
            if not (0 <= name_index < len(self.names)):
                raise UnrealPackageError("invalid property name index")
            if self.name(name_index) == "None":
                return
            info = r.u8()
            ptype = info & 0x0F
            size_desc = (info >> 4) & 0x07
            is_array = info & 0x80
            if ptype == PT_STRUCT:
                r.index()
            if size_desc < 5:
                size = _SIZE_TABLE[size_desc]
            elif size_desc == 5:
                size = r.u8()
            elif size_desc == 6:
                size = r.u16()
            else:
                size = r.u32()
            if is_array and ptype != PT_BOOL:
                b = r.u8()
                if (b & 0x80) and (b & 0xC0) == 0x80:
                    r.u8()
                elif b & 0x80:
                    r.p += 3
            r.p += size

    def read_polys(self, polys_export) -> list:
        """Decode a ``UPolys`` object into :class:`Polygon` objects.

        ``UPolys`` writes its element count as a plain int32 pair (Num, Max) —
        not a compact index — followed by that many ``FPoly`` records::

            INDEX   NumVertices
            FVector Base, Normal, TextureU, TextureV
            FVector Vertex[NumVertices]
            u32     PolyFlags
            INDEX   Actor, Texture, ItemName, iLink, iBrushPoly
            i16     PanU, PanV
        """
        r = self._body(polys_export)
        end = polys_export["offset"] + polys_export["size"]
        self._skip_properties(r, end)
        count = r.i32()
        r.i32()                          # array Max, always == Num on disk
        polygons = []
        for _ in range(count):
            n_verts = r.index()
            if not (3 <= n_verts <= 256):
                raise UnrealPackageError(f"implausible FPoly vertex count {n_verts}")
            base = r.vec()
            normal = r.vec()
            tex_u = r.vec()
            tex_v = r.vec()
            verts = [r.vec() for _ in range(n_verts)]
            poly_flags = r.u32()
            r.index()                    # Actor
            texture_ref = r.index()
            r.index()                    # ItemName
            r.index()                    # iLink
            r.index()                    # iBrushPoly
            pan_u = r.i16()
            pan_v = r.i16()
            polygons.append(Polygon(
                texture=self.object_name(texture_ref) or "",
                texture_package=self.root_package(texture_ref),
                origin=base, normal=normal, verts=verts,
                tex_u=tex_u, tex_v=tex_v, pan_u=pan_u, pan_v=pan_v,
                flags=poly_flags))
        return polygons


def _props_to_t3d_strings(pkg: Package, raw: dict):
    """Render decoded values into the textual form ``t3d.Actor`` expects."""
    props, indexed = {}, {}
    for key, entries in raw.items():
        for value, array_index in entries:
            if isinstance(value, tuple) and len(value) == 3 and all(
                    isinstance(c, float) for c in value):
                text = _fmt_vector(value)
            elif isinstance(value, tuple) and len(value) == 3 and all(
                    isinstance(c, int) for c in value):
                text = _fmt_rotator(value)
            elif (isinstance(value, tuple) and len(value) == 3
                  and isinstance(value[0], tuple)):
                text = _fmt_scale(value)
            elif isinstance(value, bool):
                text = "True" if value else "False"
            elif isinstance(value, float):
                text = _fmt_float(value)
            elif value is None:
                continue
            else:
                text = str(value)
            if array_index:
                indexed.setdefault(key, {})[array_index] = text
            elif key not in props:
                props[key] = text
    return props, indexed


def parse(data: bytes) -> Level:
    """Parse raw ``.unr`` bytes into a :class:`~unreal2unity.t3d.Level`."""
    pkg = Package(data)
    level = Level()
    polys_cache: dict = {}

    def brush_polygons(model_ref):
        """Follow Brush -> UModel -> UPolys by reference, not by name."""
        if not (0 < model_ref <= len(pkg.exports)):
            return []
        model = pkg.exports[model_ref - 1]
        if pkg.class_name(model) != "Model":
            return []
        ref = pkg.model_polys_ref(model)
        if not ref or not (0 < ref <= len(pkg.exports)):
            return []
        if ref not in polys_cache:
            target = pkg.exports[ref - 1]
            if pkg.class_name(target) != "Polys":
                return []
            try:
                polys_cache[ref] = pkg.read_polys(target)
            except (UnrealPackageError, IndexError, struct.error):
                polys_cache[ref] = []
        return list(polys_cache[ref])

    for export in pkg.exports:
        cls = pkg.class_name(export)
        if cls in ("Model", "Polys"):
            continue
        try:
            raw = pkg.properties(export)
        except (UnrealPackageError, IndexError, struct.error):
            continue
        # An AActor always carries its owning Level (and PointRegion); the
        # package's non-actor resources never do. This is what separates
        # placed actors from textures, sounds, palettes and meshes.
        if "Level" not in raw and "Region" not in raw:
            continue

        props, indexed = _props_to_t3d_strings(pkg, raw)
        actor = Actor(cls=cls, name=pkg.name(export["name"]),
                      props=props, indexed=indexed)

        # Movers are Brush subclasses and carry their own brushwork; fetching
        # geometry only for the exact class "Brush" left every door, lift and
        # platform in the level with no geometry at all.
        entries = raw.get("Brush")
        if entries:
            actor.polygons = brush_polygons(int(entries[0][0]))

        level.actors.append(actor)
        if cls == "LevelInfo":
            level.title = actor.text("Title", level.title)
            level.author = actor.text("Author", level.author)

    return level


def parse_file(path) -> Level:
    with open(path, "rb") as fh:
        return parse(fh.read())
