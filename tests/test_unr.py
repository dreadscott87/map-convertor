"""Tests for the raw ``.unr`` (UE1 binary package) reader.

The reference map used during development is copyrighted and cannot live in
the repo, so these tests build a *synthetic* UT99-style package in memory and
read it back. That covers the whole chain: header, name/import/export tables,
FCompactIndex, the state frame, tagged properties, UModel -> UPolys linkage
and FPoly geometry.

If ``UNREAL2UNITY_TEST_UNR`` points at a real ``.unr`` on disk, an extra test
parses it too.

Run with: ``python -m pytest`` (or ``python tests/test_unr.py``).
"""

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import unr  # noqa: E402


# --------------------------------------------------------------------------
# FCompactIndex
# --------------------------------------------------------------------------
def enc_index(v: int) -> bytes:
    """Encode an FCompactIndex — the inverse of :meth:`unr._Reader.index`."""
    out = bytearray()
    negative = v < 0
    v = abs(v)
    first = (0x80 if negative else 0x00) | (v & 0x3F)
    v >>= 6
    if v:
        first |= 0x40
    out.append(first)
    while v:
        b = v & 0x7F
        v >>= 7
        if v:
            b |= 0x80
        out.append(b)
    return bytes(out)


def read_index(data: bytes) -> int:
    return unr._Reader(data, 0).index()


def test_compact_index_sign_and_continue_bits():
    """On byte 0, 0x80 is the sign and 0x40 is the continue flag.

    Regression guard: swapping those two bits still decodes any value where
    both happen to be set (``-148 == d4 02``), so a round-trip test built only
    on such a value passes against a broken reader. These cases pin each bit
    independently.
    """
    assert read_index(b"\xd4\x02") == -148    # both bits set — ambiguous
    assert read_index(b"\x5b\x03") == 219     # continue only -> positive, 2 bytes
    assert read_index(b"\x40\x01") == 64      # continue only, zero low bits
    assert read_index(b"\x1b") == 27          # neither bit  -> positive, 1 byte
    assert read_index(b"\x9b") == -27         # sign only    -> negative, 1 byte


def test_compact_index_round_trip():
    for v in (0, 1, -1, 27, -27, 63, 64, -64, 219, 255, -148, 2359,
              65535, -65535, 1 << 20, -(1 << 20), (1 << 27) + 5):
        assert read_index(enc_index(v)) == v, v


# --------------------------------------------------------------------------
# Synthetic package builder
# --------------------------------------------------------------------------
MAGIC = 0x9E2A83C1
RF_HAS_STACK = 0x02000000

# Pad the name table so every meaningful name lands past index 63 and therefore
# needs the two-byte compact form — the exact case the sign/continue bug broke.
FILLER = [f"Filler{i}" for i in range(80)]

NAMES = (["None"] + FILLER + [
    "Core", "Package", "Class", "Texture", "Engine",
    "LevelInfo", "Light", "Brush", "Model", "Polys",
    "LevelInfo0", "Light0", "Brush0", "Model0", "Polys0",
    "Title", "Author", "Level", "Location", "Rotation", "MainScale",
    "LightBrightness", "LightHue", "LightSaturation", "LightRadius",
    "Vector", "Rotator", "Scale", "Wall", "Tag", "bStatic", "CsgOper",
])
N = {name: i for i, name in enumerate(NAMES)}


def vec(x, y, z):
    return struct.pack("<3f", x, y, z)


def prop(name, ptype, payload, struct_name=None, array_index=0, bool_value=False,
         names=None):
    """Encode one tagged property. ``names`` overrides the name->index table."""
    names = N if names is None else names
    size = len(payload)
    if size == 1:
        size_desc = 0
    elif size == 2:
        size_desc = 1
    elif size == 4:
        size_desc = 2
    elif size == 12:
        size_desc = 3
    elif size == 16:
        size_desc = 4
    else:
        size_desc = 5
    info = ptype | (size_desc << 4)
    if ptype == unr.PT_BOOL:
        size_desc, info = 5, ptype | (5 << 4)
        if bool_value:
            info |= 0x80
    elif array_index:
        info |= 0x80

    out = bytearray(enc_index(names[name]))
    out.append(info)
    if ptype == unr.PT_STRUCT:
        out += enc_index(names[struct_name])
    if size_desc == 5:
        out.append(0 if ptype == unr.PT_BOOL else size)
    if array_index and ptype != unr.PT_BOOL:
        assert array_index < 0x80
        out.append(array_index)
    if ptype != unr.PT_BOOL:
        out += payload
    return bytes(out)


def prop_str(name, text):
    payload = enc_index(len(text) + 1) + text.encode("latin-1") + b"\0"
    return prop(name, unr.PT_STR, payload)


def prop_obj(name, ref, names=None):
    return prop(name, unr.PT_OBJECT, enc_index(ref), names=names)


def prop_byte(name, value):
    return prop(name, unr.PT_BYTE, bytes([value]))


def prop_vec(name, x, y, z):
    return prop(name, unr.PT_STRUCT, vec(x, y, z), struct_name="Vector")


def prop_rot(name, pitch, yaw, roll):
    return prop(name, unr.PT_STRUCT, struct.pack("<3i", pitch, yaw, roll),
                struct_name="Rotator")


def prop_scale(name, x, y, z):
    payload = vec(x, y, z) + struct.pack("<f", 0.0) + bytes([5])
    return prop(name, unr.PT_STRUCT, payload, struct_name="Scale")


END = enc_index(N["None"])
STATE_FRAME = enc_index(0) + enc_index(0) + struct.pack("<q", 0) + struct.pack("<i", 0)

LEVEL_REF = 1        # export 0 == LevelInfo0
MODEL_REF = 4        # export 3 == Model0
POLYS_REF = 5        # export 4 == Polys0
TEXTURE_REF = -7     # import 6 == Wall


def build_package(with_state_frame=True):
    # ---- object bodies ----
    level_info = (prop_str("Title", "Synthetic Arena")
                  + prop_str("Author", "unreal2unity tests")
                  + prop_obj("Level", LEVEL_REF)
                  + END)

    light = ((STATE_FRAME if with_state_frame else b"")
             + prop_obj("Level", LEVEL_REF)
             + prop_vec("Location", 100.0, 200.0, 300.0)
             + prop_byte("LightBrightness", 255)
             + prop_byte("LightHue", 170)
             + prop_byte("LightSaturation", 0)
             + prop_byte("LightRadius", 128)
             + prop("bStatic", unr.PT_BOOL, b"", bool_value=True)
             + END)

    brush = (prop_obj("Level", LEVEL_REF)
             + prop_vec("Location", 10.0, 20.0, 30.0)
             + prop_rot("Rotation", 0, 16384, 0)
             + prop_scale("MainScale", 2.0, 2.0, 2.0)
             + prop_byte("CsgOper", 1)
             + prop_obj("Brush", MODEL_REF)
             + END)

    # UModel: properties, FBox (2 vectors + validity byte), FSphere (vector +
    # radius), 13 bytes of empty arrays, the Polys reference, 6 more empty
    # arrays, then RootOutside and Linked.
    model = (END
             + vec(-10.0, -10.0, -10.0) + vec(10.0, 10.0, 10.0) + bytes([1])
             + vec(0.0, 0.0, 0.0) + struct.pack("<f", 17.32)
             + bytes(13)
             + enc_index(POLYS_REF)
             + bytes(6)
             + struct.pack("<i", 1) + struct.pack("<i", 0))

    quad = [(-10.0, -10.0, 0.0), (-10.0, 10.0, 0.0),
            (10.0, 10.0, 0.0), (10.0, -10.0, 0.0)]
    fpoly = (enc_index(len(quad))
             + vec(0.0, 0.0, 0.0)            # Base
             + vec(0.0, 0.0, 1.0)            # Normal
             + vec(1.0, 0.0, 0.0)            # TextureU
             + vec(0.0, 1.0, 0.0)            # TextureV
             + b"".join(vec(*v) for v in quad)
             + struct.pack("<I", 0)          # PolyFlags
             + enc_index(0)                  # Actor
             + enc_index(TEXTURE_REF)        # Texture
             + enc_index(N["None"])          # ItemName
             + enc_index(0)                  # iLink
             + enc_index(0)                  # iBrushPoly
             + struct.pack("<hh", 0, 0))     # PanU, PanV
    polys = END + struct.pack("<ii", 1, 1) + fpoly

    bodies = [level_info, light, brush, model, polys]
    export_meta = [
        ("LevelInfo0", -2, 0x00000001),
        ("Light0", -3, RF_HAS_STACK | 1 if with_state_frame else 1),
        ("Brush0", -4, 0x00000001),
        ("Model0", -5, 0x00000001),
        ("Polys0", -6, 0x00000001),
    ]

    # ---- name table ----
    name_table = bytearray()
    for name in NAMES:
        name_table += enc_index(len(name) + 1) + name.encode("latin-1") + b"\0"
        name_table += struct.pack("<I", 0)

    header_size = 64
    name_offset = header_size
    data_offset = name_offset + len(name_table)

    # ---- object data ----
    object_data = bytearray()
    offsets = []
    for body in bodies:
        offsets.append(data_offset + len(object_data))
        object_data += body

    import_offset = data_offset + len(object_data)
    imports = [
        ("Core", "Package", 0, "Engine"),
        ("Core", "Class", -1, "LevelInfo"),
        ("Core", "Class", -1, "Light"),
        ("Core", "Class", -1, "Brush"),
        ("Core", "Class", -1, "Model"),
        ("Core", "Class", -1, "Polys"),
        ("Core", "Texture", -1, "Wall"),
    ]
    import_table = bytearray()
    for pkg_name, cls_name, outer, obj_name in imports:
        import_table += enc_index(N[pkg_name]) + enc_index(N[cls_name])
        import_table += struct.pack("<i", outer)
        import_table += enc_index(N[obj_name])

    export_offset = import_offset + len(import_table)
    export_table = bytearray()
    for (name, cls_ref, flags), body, off in zip(export_meta, bodies, offsets):
        export_table += enc_index(cls_ref) + enc_index(0)
        export_table += struct.pack("<i", 0)
        export_table += enc_index(N[name])
        export_table += struct.pack("<I", flags)
        export_table += enc_index(len(body))
        export_table += enc_index(off)

    header = struct.pack(
        "<IHHI6I", MAGIC, 68, 0, 0x00000001,
        len(NAMES), name_offset,
        len(bodies), export_offset,
        len(imports), import_offset,
    )
    header += b"\x01" * 16                      # GUID
    header += struct.pack("<I", 1)              # generation count
    header += struct.pack("<II", len(bodies), len(NAMES))
    assert len(header) == header_size, len(header)

    return bytes(header + name_table + object_data + import_table + export_table)


# --------------------------------------------------------------------------
# Package-level tests
# --------------------------------------------------------------------------
def test_package_tables_parse():
    pkg = unr.Package(build_package())
    assert pkg.version == 68
    assert len(pkg.names) == len(NAMES)
    assert pkg.names[0] == "None"
    assert len(pkg.imports) == 7
    assert len(pkg.exports) == 5
    assert [pkg.class_name(e) for e in pkg.exports] == [
        "LevelInfo", "Light", "Brush", "Model", "Polys"]


def test_export_serial_ranges_are_sane():
    pkg = unr.Package(build_package())
    previous_end = 0
    for export in pkg.exports:
        assert export["size"] > 0
        assert export["offset"] >= previous_end
        previous_end = export["offset"] + export["size"]
    assert previous_end == pkg.import_offset


def test_properties_consume_exactly_their_serial_size():
    """A desynced property reader still "works" — until it silently overruns."""
    pkg = unr.Package(build_package())
    for export in pkg.exports:
        if pkg.class_name(export) in ("Model", "Polys"):
            continue
        reader = pkg._body(export)
        pkg._skip_properties(reader, export["offset"] + export["size"])
        assert reader.p == export["offset"] + export["size"], pkg.name(export["name"])


def test_rejects_non_package():
    try:
        unr.Package(b"not an unreal package at all, really" * 4)
    except unr.UnrealPackageError:
        return
    raise AssertionError("expected UnrealPackageError for a bad magic number")


def test_rejects_unsupported_version():
    data = bytearray(build_package())
    struct.pack_into("<H", data, 4, 400)      # a UE3-era version
    try:
        unr.Package(bytes(data))
    except unr.UnrealPackageError:
        return
    raise AssertionError("expected UnrealPackageError for a non-UE1 version")


# --------------------------------------------------------------------------
# Level-level tests
# --------------------------------------------------------------------------
def _level(**kwargs):
    return unr.parse(build_package(**kwargs))


def test_level_info_title_and_author():
    lvl = _level()
    assert lvl.title == "Synthetic Arena"
    assert lvl.author == "unreal2unity tests"


def test_actors_extracted_and_resources_skipped():
    lvl = _level()
    classes = sorted(a.cls for a in lvl.actors)
    assert classes == ["Brush", "LevelInfo", "Light"]


def test_light_properties_match_t3d_accessors():
    light = _level().by_class("Light")[0]
    assert light.vec("Location") == (100.0, 200.0, 300.0)
    assert light.num("LightBrightness") == 255
    assert light.num("LightHue") == 170
    assert light.num("LightSaturation") == 0
    assert light.num("LightRadius") == 128


def test_state_frame_is_skipped():
    """Light0 carries RF_HasStack; without skipping it the props are garbage."""
    with_frame = _level(with_state_frame=True).by_class("Light")[0]
    without = _level(with_state_frame=False).by_class("Light")[0]
    assert with_frame.vec("Location") == without.vec("Location") == (100.0, 200.0, 300.0)


def test_brush_rotation_and_scale_round_trip():
    from unreal2unity.emit import _scale_of
    brush = _level().by_class("Brush")[0]
    assert brush.vec("Location") == (10.0, 20.0, 30.0)
    assert brush.rotator() == (0.0, 16384.0, 0.0)
    assert _scale_of(brush, "MainScale") == (2.0, 2.0, 2.0)


def test_brush_geometry_via_model_polys_link():
    brush = _level().by_class("Brush")[0]
    assert len(brush.polygons) == 1
    poly = brush.polygons[0]
    assert poly.texture == "Wall"
    assert poly.normal == (0.0, 0.0, 1.0)
    assert len(poly.verts) == 4
    assert poly.verts[0] == (-10.0, -10.0, 0.0)
    assert poly.verts[2] == (10.0, 10.0, 0.0)


def test_end_to_end_scene_and_obj():
    from unreal2unity import convert, emit
    lvl = _level()
    space = convert.Space()
    scene = emit.build_scene(lvl, space, "synthetic.unr", "test")
    assert scene["meta"]["title"] == "Synthetic Arena"
    assert scene["meta"]["counts"]["lights"] == 1
    assert scene["meta"]["counts"]["brushes"] == 1
    obj = emit.build_obj(lvl, space)
    assert obj.count("\nv ") == 4
    assert "\nf " in obj


# --------------------------------------------------------------------------
# Format detection (read_level dispatches on content, not filename)
# --------------------------------------------------------------------------
def _write_temp(data: bytes, suffix: str) -> str:
    import tempfile
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return path


def test_read_level_sniffs_magic_regardless_of_extension():
    import unreal2unity
    path = _write_temp(build_package(), ".t3d")   # deliberately mislabelled
    try:
        lvl = unreal2unity.read_level(path)
        assert lvl.title == "Synthetic Arena"
    finally:
        os.unlink(path)


def test_read_level_rejects_ue2_package():
    import unreal2unity
    from unreal2unity import t3d
    data = bytearray(build_package())
    struct.pack_into("<H", data, 4, 121)          # a UT2004-era version
    path = _write_temp(bytes(data), ".ut2")
    try:
        unreal2unity.read_level(path)
    except t3d.MapFormatError as exc:
        assert "Unreal Engine 2+" in str(exc)
        return
    finally:
        os.unlink(path)
    raise AssertionError("expected MapFormatError for a UE2 package")


def test_read_level_rejects_file_that_is_not_a_map():
    import unreal2unity
    from unreal2unity import t3d
    path = _write_temp(b"# just some notes\nnothing map-like here\n", ".t3d")
    try:
        unreal2unity.read_level(path)
    except t3d.MapFormatError:
        return
    finally:
        os.unlink(path)
    raise AssertionError("expected MapFormatError for a non-map file")


# --------------------------------------------------------------------------
# Optional: parse a real package when one is available
# --------------------------------------------------------------------------
def test_real_package_if_available():
    path = os.environ.get("UNREAL2UNITY_TEST_UNR")
    if not path or not os.path.exists(path):
        return
    lvl = unr.parse_file(path)
    assert lvl.actors, "no actors parsed from the real package"
    brushes = lvl.by_class("Brush")
    assert brushes, "no brushes parsed from the real package"
    assert any(b.polygons for b in brushes), "no brush geometry parsed"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
