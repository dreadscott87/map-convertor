"""Tests for skybox separation and PolyFlags handling.

UT builds the sky as a real room off to one side of the level. These check that
the room (and only the room) is pulled out of the playable mesh, that
fake-backdrop faces are dropped, and that the sky mesh is re-centred on its
SkyZoneInfo so a Unity sky camera can sit at the origin.

Run with: ``python -m pytest`` (or ``python tests/test_sky.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import convert, emit, sky  # noqa: E402
from unreal2unity.t3d import Actor, Level, Polygon  # noqa: E402


def _box(cx, cy, cz, half, texture="T", flags=0):
    """Six axis-aligned quads forming a cube centred on the origin."""
    h = half
    corners = {
        "-x": [(-h, -h, -h), (-h, -h, h), (-h, h, h), (-h, h, -h)],
        "+x": [(h, -h, -h), (h, h, -h), (h, h, h), (h, -h, h)],
        "-y": [(-h, -h, -h), (h, -h, -h), (h, -h, h), (-h, -h, h)],
        "+y": [(-h, h, -h), (-h, h, h), (h, h, h), (h, h, -h)],
        "-z": [(-h, -h, -h), (-h, h, -h), (h, h, -h), (h, -h, -h)],
        "+z": [(-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h)],
    }
    polys = []
    for verts in corners.values():
        polys.append(Polygon(texture=texture, origin=verts[0],
                             normal=(0.0, 0.0, 1.0), verts=list(verts),
                             tex_u=(1.0, 0.0, 0.0), tex_v=(0.0, 1.0, 0.0),
                             flags=flags))
    actor = Actor(cls="Brush", name=f"Brush_{cx}_{cy}_{cz}",
                  props={"Location": f"(X={cx},Y={cy},Z={cz})",
                         "CsgOper": "CSG_Add"})
    actor.polygons = polys
    return actor


def _level(with_sky=True, sky_origin=(10000.0, 0.0, 0.0)):
    lvl = Level()
    # Playable geometry near the origin.
    lvl.actors.append(_box(0, 0, 0, 100))
    lvl.actors.append(_box(300, 0, 0, 100))
    if with_sky:
        sx, sy, sz = sky_origin
        # A big room far away, plus a decoration inside it.
        room = _box(sx, sy, sz, 2000, texture="Stars")
        room.name = "SkyRoom"
        lvl.actors.append(room)
        moon = _box(sx + 500, sy, sz, 50, texture="Moon")
        moon.name = "Moon"
        lvl.actors.append(moon)
        info = Actor(cls="SkyZoneInfo", name="SkyZoneInfo0",
                     props={"Location": f"(X={sx},Y={sy},Z={sz})"})
        lvl.actors.append(info)
    return lvl


def _split(level):
    return sky.split(level, emit.brush_world_bounds(level))


def test_no_skyzone_means_no_sky():
    zones, ids = _split(_level(with_sky=False))
    assert zones == []
    assert ids == set()


def test_finds_sky_room_and_its_contents():
    lvl = _level()
    zones, ids = _split(lvl)
    assert len(zones) == 1
    zone = zones[0]
    assert zone["name"] == "SkyZoneInfo0"
    names = {a.name for a in lvl.by_class("Brush") if id(a) in ids}
    assert names == {"SkyRoom", "Moon"}, names


def test_playable_geometry_is_untouched():
    lvl = _level()
    _, ids = _split(lvl)
    play = [a for a in lvl.by_class("Brush") if id(a) not in ids]
    assert {a.name for a in play} == {"Brush_0_0_0", "Brush_300_0_0"}


def test_smallest_enclosing_brush_wins():
    """A huge backdrop brush must not be mistaken for the sky room."""
    lvl = _level(sky_origin=(0.0, 0.0, 0.0))
    # A vast brush that also encloses the SkyZoneInfo at the origin.
    huge = _box(0, 0, 0, 50000, texture="Backdrop")
    huge.name = "HugeBackdrop"
    lvl.actors.insert(0, huge)
    zones, _ = _split(lvl)
    assert len(zones) == 1
    # The room chosen should be the smaller one, not the vast brush.
    room_names = {a.name for a in lvl.by_class("Brush")
                  if id(a) in zones[0]["brushes"]}
    assert "SkyRoom" in room_names


def test_sky_mesh_is_recentred_on_the_zone_origin():
    lvl = _level(sky_origin=(10000.0, 0.0, 0.0))
    zones, _ = _split(lvl)
    space = convert.Space(uu_per_metre=1.0)
    obj = emit.build_obj(lvl, space, only=zones[0]["brushes"],
                         offset=zones[0]["origin"])
    xs = [float(l.split()[1]) for l in obj.splitlines() if l.startswith("v ")]
    ys = [float(l.split()[2]) for l in obj.splitlines() if l.startswith("v ")]
    zs = [float(l.split()[3]) for l in obj.splitlines() if l.startswith("v ")]
    # Unity X comes from Unreal Y, Unity Z from Unreal X; the room spans
    # +/-2000 about the SkyZoneInfo, so every axis must straddle zero.
    assert min(zs) < 0 < max(zs), "sky not re-centred along the offset axis"
    assert min(xs) < 0 < max(xs)
    assert min(ys) < 0 < max(ys)
    assert abs(min(zs)) <= 2600 and abs(max(zs)) <= 2600


def test_main_mesh_excludes_sky():
    lvl = _level()
    _, ids = _split(lvl)
    space = convert.Space(uu_per_metre=1.0)
    full = emit.build_obj(lvl, space)
    play = emit.build_obj(lvl, space, exclude=ids)
    assert play.count("\nv ") < full.count("\nv ")
    # 2 playable boxes * 6 quads * 4 verts
    assert play.count("\nv ") == 48


def test_fake_backdrop_faces_are_dropped():
    lvl = Level()
    solid = _box(0, 0, 0, 100)
    window = _box(300, 0, 0, 100, flags=sky.PF_FAKE_BACKDROP)
    lvl.actors += [solid, window]
    space = convert.Space(uu_per_metre=1.0)
    kept = emit.build_obj(lvl, space, drop_flags=sky.HIDDEN_FLAGS)
    assert kept.count("\nv ") == 24, "only the solid box should survive"


def test_invisible_and_portal_faces_are_dropped():
    lvl = Level()
    lvl.actors.append(_box(0, 0, 0, 100, flags=sky.PF_INVISIBLE))
    lvl.actors.append(_box(300, 0, 0, 100, flags=sky.PF_PORTAL))
    lvl.actors.append(_box(600, 0, 0, 100))
    space = convert.Space(uu_per_metre=1.0)
    kept = emit.build_obj(lvl, space, drop_flags=sky.HIDDEN_FLAGS)
    assert kept.count("\nv ") == 24


def test_sky_mesh_keeps_fake_backdrop_faces():
    """Inside the sky room there is no further sky to show through to."""
    lvl = Level()
    room = _box(0, 0, 0, 100, flags=sky.PF_FAKE_BACKDROP)
    lvl.actors.append(room)
    space = convert.Space(uu_per_metre=1.0)
    kept = emit.build_obj(lvl, space, drop_flags=sky.SKY_HIDDEN_FLAGS)
    assert kept.count("\nv ") == 24


def test_select_sky_prefers_the_matching_detail_level():
    """UE1 has no per-zone sky: LinkToSkybox picks one by detail level.

    Every shipped UT99 map that carries two skies pairs a detailed one with a
    cut-down one, and none of them serialises ZoneInfo.SkyZone.
    """
    low = {"name": "SkyZoneInfo1", "high_detail": False}
    high = {"name": "SkyZoneInfo0", "high_detail": True}
    assert sky.select_sky([high, low], prefer_high_detail=True) == 0
    assert sky.select_sky([high, low], prefer_high_detail=False) == 1
    assert sky.select_sky([low, high], prefer_high_detail=True) == 1


def test_select_sky_falls_back_to_the_last_zone():
    """UT assigns in a loop with no break, so the last one wins."""
    a = {"name": "A", "high_detail": False}
    b = {"name": "B", "high_detail": False}
    assert sky.select_sky([a, b], prefer_high_detail=True) == 1
    assert sky.select_sky([]) is None
    assert sky.select_sky([a]) == 0


def test_sky_zone_records_its_detail_flag():
    lvl = _level()
    info = [a for a in lvl.actors if a.cls == "SkyZoneInfo"][0]
    info.props["bHighDetail"] = "True"
    zones, _ = _split(lvl)
    assert zones[0]["high_detail"] is True


def test_multiple_sky_zones_are_reported_separately():
    lvl = _level(sky_origin=(10000.0, 0.0, 0.0))
    second = _box(-10000, 0, 0, 2000, texture="Stars2")
    second.name = "SkyRoom2"
    lvl.actors.append(second)
    lvl.actors.append(Actor(cls="SkyZoneInfo", name="SkyZoneInfo1",
                            props={"Location": "(X=-10000,Y=0,Z=0)"}))
    zones, ids = _split(lvl)
    assert len(zones) == 2
    assert {z["name"] for z in zones} == {"SkyZoneInfo0", "SkyZoneInfo1"}
    names = {a.name for a in lvl.by_class("Brush") if id(a) in ids}
    assert names == {"SkyRoom", "Moon", "SkyRoom2"}


def test_two_sided_faces_are_duplicated_in_the_mesh():
    """UT drew these from both sides.

    Done in the mesh rather than by disabling backface culling, because the
    built-in Standard shader exposes no cull mode at all — so a material-only
    fix would silently do nothing.
    """
    space = convert.Space(uu_per_metre=1.0)

    plain = Level()
    plain.actors.append(_box(0, 0, 0, 100))
    one_way = emit.build_obj(plain, space)

    both = Level()
    both.actors.append(_box(0, 0, 0, 100, flags=sky.PF_TWO_SIDED))
    two_way = emit.build_obj(both, space)

    faces_one = one_way.count("\nf ")
    faces_two = two_way.count("\nf ")
    assert faces_two == faces_one * 2, (faces_one, faces_two)
    # Each duplicated face needs its own reversed normal.
    assert two_way.count("\nvn ") == one_way.count("\nvn ") * 2
    # Vertices are shared, not duplicated.
    assert two_way.count("\nv ") == one_way.count("\nv ")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
