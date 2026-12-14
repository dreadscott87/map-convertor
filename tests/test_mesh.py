"""Tests for UE1 vertex meshes and class-default lookup.

Two things had to be true before decorations could be converted: the mesh
format had to decode, and the *class* had to be readable — a map records only
which actor is placed, never which mesh it draws.

Set ``UNREAL2UNITY_TEST_U`` to a UT99 ``.u`` script package to exercise both
against real data.

Run with: ``python -m pytest`` (or ``python tests/test_mesh.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import convert, emit, mesh  # noqa: E402


def _mesh(**kwargs):
    defaults = dict(
        name="Torch", package="P",
        verts=[(0, 0, 0), (100, 0, 0), (0, 100, 0)],
        faces=[(0, 1, 2, 0)],
        wedges=[(0, 0, 0), (1, 255, 0), (2, 0, 255)],
        materials=[(0, 0)],
        textures=["FlameT"],
        scale=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0),
        rot_origin=(0, 0, 0),
    )
    defaults.update(kwargs)
    return mesh.Mesh(**defaults)


def test_vertex_unpacking_is_signed():
    """FMeshVert packs X:11, Y:11, Z:10 into one word, all signed."""
    assert mesh.unpack_vertex(0) == (0, 0, 0)
    assert mesh.unpack_vertex(1) == (1, 0, 0)
    assert mesh.unpack_vertex(1 << 11) == (0, 1, 0)
    assert mesh.unpack_vertex(1 << 22) == (0, 0, 1)
    # Top bit of each field means negative.
    x, y, z = mesh.unpack_vertex(0x400 | (0x400 << 11) | (0x200 << 22))
    assert x < 0 and y < 0 and z < 0


def test_vertex_fields_do_not_bleed_into_each_other():
    packed = (5 & 0x7FF) | ((7 & 0x7FF) << 11) | ((9 & 0x3FF) << 22)
    assert mesh.unpack_vertex(packed) == (5, 7, 9)


def test_texture_lookup_goes_through_the_material():
    m = _mesh(materials=[(0, 1), (0, 0)], textures=["A", "B"])
    assert m.texture_for(0) == "B"
    assert m.texture_for(1) == "A"
    assert m.texture_for(9) == ""          # out of range, not a crash


def test_obj_has_one_vertex_per_wedge():
    """Wedges, not vertices: a corner shared by faces can carry two UVs."""
    m = _mesh(wedges=[(0, 0, 0), (0, 255, 0), (1, 0, 0)])
    obj = emit.build_mesh_obj(m, convert.Space(uu_per_metre=1.0))
    assert obj.count("\nv ") == 3, "one OBJ vertex per wedge"
    assert obj.count("\nvt ") == 3


def test_obj_applies_scale_and_origin():
    m = _mesh(verts=[(10, 0, 0), (0, 10, 0), (0, 0, 10)],
              scale=(2.0, 2.0, 2.0), origin=(5.0, 0.0, 0.0))
    obj = emit.build_mesh_obj(m, convert.Space(uu_per_metre=1.0))
    zs = [float(l.split()[3]) for l in obj.splitlines() if l.startswith("v ")]
    # Subtract the raw X pivot before scaling into Unity Z.
    assert zs == [10.0, -10.0, -10.0], zs



def test_obj_is_pre_mirrored_for_unitys_importer():
    """Unity negates OBJ X on import, so the file must carry it negated."""
    m = _mesh(verts=[(0, 10, 0), (0, 10, 0), (0, 10, 0)])
    obj = emit.build_mesh_obj(m, convert.Space(uu_per_metre=1.0))
    xs = {float(l.split()[1]) for l in obj.splitlines() if l.startswith("v ")}
    assert xs == {-10.0}, "Unreal Y=10 is Unity X=10, written as -10"

def test_obj_groups_faces_by_texture():
    m = _mesh(faces=[(0, 1, 2, 0), (0, 1, 2, 1)],
              materials=[(0, 0), (0, 1)], textures=["A", "B"])
    obj = emit.build_mesh_obj(m, convert.Space())
    assert "usemtl A" in obj and "usemtl B" in obj


def test_obj_skips_faces_referencing_missing_wedges():
    m = _mesh(faces=[(0, 1, 99, 0)])
    obj = emit.build_mesh_obj(m, convert.Space())
    assert obj.count("\nf ") == 0


def test_untextured_faces_still_get_a_material_name():
    """A usemtl with no newmtl makes Unity drop every material on the mesh."""
    m = _mesh(materials=[], textures=[])
    obj = emit.build_mesh_obj(m, convert.Space())
    assert "usemtl untextured" in obj


def test_decorations_carry_placement():
    from unreal2unity.t3d import Actor, Level
    lvl = Level()
    lvl.actors.append(Actor(cls="TorchFlame", name="Torch0", props={
        "Location": "(X=100,Y=0,Z=0)", "Rotation": "(Yaw=16384)",
        "DrawScale": "2.0"}))
    lvl.actors.append(Actor(cls="Unrelated", name="X", props={
        "Location": "(X=0,Y=0,Z=0)"}))
    class_meshes = {"TorchFlame": {"mesh": "FlameM", "package": "P",
                                   "skin": "", "draw_scale": 1.0}}
    out = emit.build_decorations(lvl, convert.Space(uu_per_metre=1.0), class_meshes)
    assert len(out) == 1
    entry = out[0]
    assert entry["mesh"] == "FlameM"
    assert entry["draw_scale"] == 2.0, "the actor's DrawScale wins over the default"
    assert entry["yaw"] == 270.0


def test_decorations_empty_without_class_meshes():
    from unreal2unity.t3d import Actor, Level
    lvl = Level()
    lvl.actors.append(Actor(cls="TorchFlame", name="t",
                            props={"Location": "(X=0,Y=0,Z=0)"}))
    assert emit.build_decorations(lvl, convert.Space(), {}) == []


def test_real_script_package_if_available():
    """Every mesh must parse with an exact byte fit, or the layout is wrong."""
    path = os.environ.get("UNREAL2UNITY_TEST_U")
    if not path or not os.path.exists(path):
        return
    from unreal2unity import classes, texture

    pkg = texture.open_package(path)
    total = sum(1 for e in pkg.exports
                if pkg.class_name(e) in mesh.MESH_CLASSES)
    if not total:
        return
    meshes = mesh.load_meshes(pkg)
    assert len(meshes) == total, f"only {len(meshes)}/{total} meshes parsed"
    for m in meshes.values():
        assert m.verts, m.name
        if m.faces:
            assert max(max(f[:3]) for f in m.faces) < len(m.wedges), m.name

    # And a class must be able to name its mesh, or nothing can be placed.
    found = classes.find_actor_meshes([pkg], None)
    if found:
        for info in found.values():
            assert info["mesh"].lower() in {n.lower() for n in meshes}


def test_class_lookup_is_case_insensitive():
    """Maps place "lightbox"; Botpack.u defines "LightBox".

    Exercised against a real package, because a hand-built stub cannot carry a
    parseable defaults block — and a test that only asserts an empty result
    would pass whether or not the matching works.
    """
    path = os.environ.get("UNREAL2UNITY_TEST_U")
    if not path or not os.path.exists(path):
        return
    from unreal2unity import classes, texture

    pkg = texture.open_package(path)
    exact = classes.find_actor_meshes([pkg], None)
    if not exact:
        return
    original = next(iter(exact))
    mangled = original.swapcase()
    if mangled == original:
        return
    found = classes.find_actor_meshes([pkg], {mangled})
    assert mangled in found, f"{mangled!r} did not match {original!r}"
    assert found[mangled]["mesh"] == exact[original]["mesh"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
