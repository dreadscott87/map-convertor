"""Tests for UE1 texture decoding, PNG writing and UV generation.

Like ``test_unr.py`` these build synthetic packages in memory, so no
copyrighted texture library is required. Set ``UNREAL2UNITY_TEST_UTX`` to a
real ``.utx`` to additionally exercise one.
"""

import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import emit, texture, unr  # noqa: E402
from unreal2unity.t3d import Polygon  # noqa: E402
from test_unr import NAMES, N, enc_index, prop, prop_obj, END  # noqa: E402


# --------------------------------------------------------------------------
# PNG writing
# --------------------------------------------------------------------------
def test_write_png_round_trips_through_zlib():
    import tempfile
    w, h = 4, 3
    pixels = bytes(range(w * h * 4))
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        texture.write_png(path, w, h, pixels)
        data = open(path, "rb").read()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        # Walk the chunks and pull IHDR/IDAT back out.
        pos, chunks = 8, {}
        while pos < len(data):
            length, = struct.unpack_from(">I", data, pos)
            tag = data[pos + 4:pos + 8]
            payload = data[pos + 8:pos + 8 + length]
            crc, = struct.unpack_from(">I", data, pos + 8 + length)
            assert crc == zlib.crc32(tag + payload) & 0xFFFFFFFF, tag
            chunks[tag] = payload
            pos += 12 + length
        assert struct.unpack(">IIBBBBB", chunks[b"IHDR"]) == (w, h, 8, 6, 0, 0, 0)
        raw = zlib.decompress(chunks[b"IDAT"])
        # Each row is a filter byte followed by the RGBA scanline.
        assert len(raw) == h * (1 + w * 4)
        recovered = b"".join(raw[y * (1 + w * 4) + 1:(y + 1) * (1 + w * 4)]
                             for y in range(h))
        assert recovered == pixels
        assert b"IEND" in chunks
    finally:
        os.unlink(path)


# --------------------------------------------------------------------------
# A synthetic texture package
# --------------------------------------------------------------------------
TEX_NAMES = NAMES + ["Palette", "MyTex", "TwinPalette", "OtherTex",
                     "USize", "VSize", "bMasked"]
TN = {name: i for i, name in enumerate(TEX_NAMES)}

MAGIC = 0x9E2A83C1


def _mip(width, height, indices):
    """One serialised mipmap (package version >= 63 form)."""
    body = enc_index(len(indices)) + bytes(indices)
    # WidthOffset is informational for us; the reader skips it.
    return struct.pack("<I", 0) + body + struct.pack("<II", width, height) + bytes([8, 8])


def build_texture_package(width=4, height=4, masked=False, duplicate_palettes=True):
    """A package with two same-named palettes, to catch name-based lookup.

    ``Palette`` appears twice with different colours; the two textures point at
    different ones. A reader resolving palettes by *name* gets one of them
    wrong — which is exactly the bug this guards.
    """
    red = END + enc_index(256) + b"".join(bytes((255, 0, 0, 255)) for _ in range(256))
    blue = END + enc_index(256) + b"".join(bytes((0, 0, 255, 255)) for _ in range(256))

    def texture_body(palette_ref, mask):
        props = (prop("USize", unr.PT_INT, struct.pack("<i", width), names=TN)
                 + prop("VSize", unr.PT_INT, struct.pack("<i", height), names=TN)
                 + prop_obj("Palette", palette_ref, names=TN))
        if mask:
            props += prop("bMasked", unr.PT_BOOL, b"", bool_value=True, names=TN)
        props += END
        indices = [(i % 256) for i in range(width * height)]
        return props + bytes([1]) + _mip(width, height, indices)

    # exports: 1=Palette(red) 2=Palette(blue) 3=MyTex->1 4=OtherTex->2
    bodies = [red, blue, texture_body(1, masked), texture_body(2, False)]
    meta = [("Palette", -1), ("Palette", -1), ("MyTex", -2), ("OtherTex", -2)]
    if not duplicate_palettes:
        meta[1] = ("TwinPalette", -1)

    name_table = bytearray()
    for name in TEX_NAMES:
        name_table += enc_index(len(name) + 1) + name.encode("latin-1") + b"\0"
        name_table += struct.pack("<I", 0)

    header_size = 64
    name_offset = header_size
    data_offset = name_offset + len(name_table)
    object_data = bytearray()
    offsets = []
    for body in bodies:
        offsets.append(data_offset + len(object_data))
        object_data += body

    import_offset = data_offset + len(object_data)
    imports = [("Core", "Class", 0, "Palette"), ("Core", "Class", 0, "Texture")]
    import_table = bytearray()
    for pkg_name, cls_name, outer, obj_name in imports:
        import_table += enc_index(TN[pkg_name]) + enc_index(TN[cls_name])
        import_table += struct.pack("<i", outer) + enc_index(TN[obj_name])

    export_offset = import_offset + len(import_table)
    export_table = bytearray()
    for (name, cls_ref), body, off in zip(meta, bodies, offsets):
        export_table += enc_index(cls_ref) + enc_index(0)
        export_table += struct.pack("<i", 0) + enc_index(TN[name])
        export_table += struct.pack("<I", 1) + enc_index(len(body)) + enc_index(off)

    header = struct.pack("<IHHI6I", MAGIC, 68, 0, 1,
                         len(TEX_NAMES), name_offset,
                         len(bodies), export_offset,
                         len(imports), import_offset)
    header += b"\x02" * 16 + struct.pack("<I", 1)
    header += struct.pack("<II", len(bodies), len(TEX_NAMES))
    assert len(header) == header_size
    return bytes(header + name_table + object_data + import_table + export_table)


def test_decodes_texture_pixels():
    pkg = unr.Package(build_texture_package())
    textures = texture.load_textures(pkg)
    assert set(textures) == {"MyTex", "OtherTex"}
    tex = textures["MyTex"]
    assert (tex.width, tex.height) == (4, 4)
    assert len(tex.rgba) == 4 * 4 * 4
    assert tex.rgba[0:4] == bytes((255, 0, 0, 255))       # from the red palette


def test_palette_resolved_by_reference_not_name():
    """Two palettes share the name 'Palette'; each texture must get its own."""
    pkg = unr.Package(build_texture_package())
    names = [pkg.name(e["name"]) for e in pkg.exports]
    assert names.count("Palette") == 2, "fixture should have colliding names"
    textures = texture.load_textures(pkg)
    assert textures["MyTex"].rgba[0:4] == bytes((255, 0, 0, 255))
    assert textures["OtherTex"].rgba[0:4] == bytes((0, 0, 255, 255))


def test_masked_texture_makes_index_zero_transparent():
    plain = texture.load_textures(unr.Package(build_texture_package(masked=False)))
    masked = texture.load_textures(unr.Package(build_texture_package(masked=True)))
    assert plain["MyTex"].masked is False
    assert masked["MyTex"].masked is True
    # index 0 is the first pixel in the fixture
    assert plain["MyTex"].rgba[3] == 255
    assert masked["MyTex"].rgba[3] == 0


def test_load_textures_honours_wanted_filter():
    pkg = unr.Package(build_texture_package())
    assert set(texture.load_textures(pkg, wanted={"OtherTex"})) == {"OtherTex"}


# --------------------------------------------------------------------------
# UV generation
# --------------------------------------------------------------------------
def _quad(size=128.0, tex_u=(1.0, 0.0, 0.0), tex_v=(0.0, 1.0, 0.0), pan=(0, 0)):
    return Polygon(
        texture="T", origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0),
        verts=[(0.0, 0.0, 0.0), (size, 0.0, 0.0), (size, size, 0.0), (0.0, size, 0.0)],
        tex_u=tex_u, tex_v=tex_v, pan_u=pan[0], pan_v=pan[1])


def test_uvs_span_exactly_one_tile_when_face_matches_texture():
    uvs = emit.polygon_uvs(_quad(128.0), 128, 128)
    assert uvs[0] == (0.0, -0.0)
    assert uvs[1][0] == 1.0            # 128 UU across a 128 px texture
    assert uvs[2] == (1.0, -1.0)


def test_uvs_tile_when_face_is_larger_than_texture():
    uvs = emit.polygon_uvs(_quad(256.0), 128, 128)
    assert uvs[2] == (2.0, -2.0), "a 256 UU face on a 128 px texture spans 2 tiles"


def test_uvs_apply_pan_offset():
    uvs = emit.polygon_uvs(_quad(128.0, pan=(64, 32)), 128, 128)
    assert uvs[0] == (0.5, -0.25)


def test_uv_v_axis_is_flipped_for_unity():
    """Unreal's texture V runs down the image; OBJ and Unity run up."""
    uvs = emit.polygon_uvs(_quad(128.0), 128, 128)
    assert all(v <= 0.0 for _, v in uvs)


def test_uvs_scale_with_non_square_textures():
    uvs = emit.polygon_uvs(_quad(128.0), 64, 256)
    assert uvs[2] == (2.0, -0.5)


# --------------------------------------------------------------------------
# OBJ / MTL emission
# --------------------------------------------------------------------------
class _FakeTex:
    def __init__(self, w, h, masked=False):
        self.width, self.height, self.masked = w, h, masked


def _level_with_brush():
    from unreal2unity.t3d import Actor, Level
    lvl = Level()
    brush = Actor(cls="Brush", name="Brush0",
                  props={"Location": "(X=0,Y=0,Z=0)", "CsgOper": "CSG_Add"})
    brush.polygons = [_quad(128.0)]
    lvl.actors.append(brush)
    return lvl


def test_obj_without_textures_has_no_uvs():
    from unreal2unity import convert
    obj = emit.build_obj(_level_with_brush(), convert.Space())
    assert "\nvt " not in obj
    assert "usemtl" not in obj
    assert "//" in obj                  # v//vn form


def test_obj_with_textures_has_uvs_and_material_groups():
    from unreal2unity import convert
    obj = emit.build_obj(_level_with_brush(), convert.Space(),
                         textures={"T": _FakeTex(128, 128)},
                         mtl_name="geometry.mtl")
    assert "mtllib geometry.mtl" in obj
    assert "\nvt " in obj
    assert "usemtl T" in obj
    faces = [l for l in obj.splitlines() if l.startswith("f ")]
    assert faces and all(len(tok.split("/")) == 3 for l in faces for tok in l.split()[1:])


def test_mtl_references_png_and_alpha_for_masked():
    mtl = emit.build_mtl({"T": _FakeTex(128, 128, masked=True),
                          "P": _FakeTex(64, 64)}, {"T", "P"})
    assert "newmtl T" in mtl and "newmtl P" in mtl
    assert "map_Kd textures/T.png" in mtl
    assert "map_d textures/T.png" in mtl, "masked textures need an alpha map"
    assert "map_d textures/P.png" not in mtl


def test_mtl_covers_textures_that_could_not_be_found():
    """A material is still emitted so the mesh binding stays valid."""
    mtl = emit.build_mtl({}, {"Missing"})
    assert "newmtl Missing" in mtl
    assert "map_Kd" not in mtl


# --------------------------------------------------------------------------
# Optional: a real .utx
# --------------------------------------------------------------------------
def test_real_utx_if_available():
    path = os.environ.get("UNREAL2UNITY_TEST_UTX")
    if not path or not os.path.exists(path):
        return
    pkg = texture.open_package(path)
    textures = texture.load_textures(pkg)
    assert textures, "no textures decoded from the real package"
    for tex in textures.values():
        assert len(tex.rgba) == tex.width * tex.height * 4
        assert tex.width > 0 and tex.height > 0


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
