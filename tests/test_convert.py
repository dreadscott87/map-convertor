"""Tests for the T3D parser and Unreal->Unity conversion.

Run with: ``python -m pytest`` (or ``python tests/test_convert.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import convert, emit, t3d  # noqa: E402

SAMPLE = """
Begin Map
Begin Actor Class=LevelInfo Name=LevelInfo0
   Title="Test Arena"
   Author="Tester"
End Actor
Begin Actor Class=Light Name=Light0
   Location=(X=100.000000,Y=200.000000,Z=300.000000)
   LightBrightness=255
   LightHue=170
   LightSaturation=0
   LightRadius=128
End Actor
Begin Actor Class=PlayerStart Name=PlayerStart0
   Location=(X=0.000000,Y=0.000000,Z=52.500000)
   Rotation=(Yaw=16384)
End Actor
Begin Actor Class=Teleporter Name=Teleporter0
   URL="dest1"
   Tag="src1"
   Location=(X=10.0,Y=0.0,Z=0.0)
End Actor
Begin Actor Class=Brush Name=Brush0
   CsgOper=CSG_Add
   Location=(X=0.000000,Y=0.000000,Z=0.000000)
   Begin Brush Name=Brush
     Begin PolyList
       Begin Polygon Texture=Wall
         Origin   0.0,0.0,0.0
         Normal   0.0,0.0,1.0
         Vertex   -10.0,-10.0,0.0
         Vertex   -10.0,+10.0,0.0
         Vertex   +10.0,+10.0,0.0
         Vertex   +10.0,-10.0,0.0
       End Polygon
     End PolyList
   End Brush
End Actor
End Map
"""


def _level():
    return t3d.parse(SAMPLE)


def test_parses_level_info():
    lvl = _level()
    assert lvl.title == "Test Arena"
    assert lvl.author == "Tester"


def test_actor_counts():
    lvl = _level()
    assert len(lvl.by_class("Light")) == 1
    assert len(lvl.by_class("PlayerStart")) == 1
    assert len(lvl.by_class("Teleporter")) == 1
    assert len(lvl.by_class("Brush")) == 1


def test_brush_polygon_captured():
    lvl = _level()
    brush = lvl.by_class("Brush")[0]
    assert len(brush.polygons) == 1
    assert brush.polygons[0].texture == "Wall"
    assert len(brush.polygons[0].verts) == 4


def test_coordinate_axis_swap():
    # Unreal (X=100,Y=200,Z=300) -> Unity (Y,Z,X) scaled.
    sp = convert.Space(uu_per_metre=100.0)  # 1 UU = 1 cm for easy maths
    assert sp.point((100.0, 200.0, 300.0)) == [2.0, 3.0, 1.0]


def test_yaw_conversion():
    # Yaw 16384 == 90 degrees in Unreal; Unity yaw is negated -> 270.
    assert abs(convert.yaw_to_unity_deg(16384) - 270.0) < 1e-6
    assert abs(convert.yaw_to_unity_deg(0) - 0.0) < 1e-6


def test_light_colour_saturation_convention():
    # Unreal LightSaturation is inverted: 255 == white, 0 == fully saturated.
    white = convert.unreal_light_to_rgb(hue=170, sat=255, brightness=255)
    assert white == [1.0, 1.0, 1.0]
    # Fully saturated at full brightness/value -> a pure hue (not grey).
    coloured = convert.unreal_light_to_rgb(hue=170, sat=0, brightness=255)
    assert min(coloured) == 0.0 and max(coloured) == 1.0


def test_scene_build_shape():
    sp = convert.Space()
    scene = emit.build_scene(_level(), sp, "sample.t3d", "test")
    assert scene["meta"]["title"] == "Test Arena"
    assert scene["meta"]["counts"]["lights"] == 1
    assert scene["teleporters"][0]["url"] == "dest1"
    assert scene["teleporters"][0]["tag"] == "src1"


def test_obj_has_geometry():
    sp = convert.Space()
    obj = emit.build_obj(_level(), sp)
    assert obj.count("\nv ") == 4  # one quad
    assert "\nf " in obj  # triangulated faces present




# --- movers -----------------------------------------------------------------
MOVER_SAMPLE = """
Begin Map
Begin Actor Class=Mover Name=Mover0
   Tag="door1"
   MoveTime=0.500000
   StayOpenTime=3.000000
   InitialState=TriggerControl
   KeyPos(1)=(X=0.000000,Y=128.000000,Z=0.000000)
   Location=(X=100.000000,Y=0.000000,Z=0.000000)
   Begin Brush Name=Brush
     Begin PolyList
       Begin Polygon Texture=Door
         Origin   0.0,0.0,0.0
         Normal   0.0,0.0,1.0
         Vertex   -8.0,-8.0,0.0
         Vertex   -8.0,+8.0,0.0
         Vertex   +8.0,+8.0,0.0
         Vertex   +8.0,-8.0,0.0
       End Polygon
     End PolyList
   End Brush
End Actor
Begin Actor Class=Brush Name=Wall0
   CsgOper=CSG_Add
   Location=(X=0.000000,Y=0.000000,Z=0.000000)
   Begin Brush Name=Brush
     Begin PolyList
       Begin Polygon Texture=Wall
         Origin   0.0,0.0,0.0
         Normal   0.0,0.0,1.0
         Vertex   -10.0,-10.0,0.0
         Vertex   -10.0,+10.0,0.0
         Vertex   +10.0,+10.0,0.0
         Vertex   +10.0,-10.0,0.0
       End Polygon
     End PolyList
   End Brush
End Actor
End Map
"""


def _mover_level():
    return t3d.parse(MOVER_SAMPLE)


def test_mover_is_recognised():
    lvl = _mover_level()
    movers = [a for a in lvl.actors if emit.is_mover(a)]
    assert len(movers) == 1 and movers[0].polygons


def test_movers_are_kept_out_of_the_level_mesh():
    """A door must travel separately, not be welded into the static geometry."""
    sp = convert.Space(uu_per_metre=1.0)
    obj = emit.build_obj(_mover_level(), sp)
    assert obj.count("\nv ") == 4, "only the wall belongs in the level mesh"


def test_mover_mesh_is_emitted_when_asked_for_by_id():
    lvl = _mover_level()
    mover = [a for a in lvl.actors if emit.is_mover(a)][0]
    sp = convert.Space(uu_per_metre=1.0)
    obj = emit.build_obj(lvl, sp, only={id(mover)}, offset=mover.vec("Location"))
    assert obj.count("\nv ") == 4


def test_mover_keys_and_timing():
    sp = convert.Space(uu_per_metre=1.0)
    movers = emit.build_movers(_mover_level(), sp)
    assert len(movers) == 1
    m = movers[0]
    assert m["tag"] == "door1"
    assert m["move_time"] == 0.5
    assert m["stay_open_time"] == 3.0
    assert m["initial_state"] == "TriggerControl"
    # Key 0 is absent from the file (it equals the default) and must still exist.
    assert len(m["keys"]) == 2
    assert m["keys"][0]["position"] == [0.0, 0.0, 0.0]
    # Unreal Y=128 becomes Unity X=128 under the axis swap.
    assert m["keys"][1]["position"] == [128.0, 0.0, 0.0]


def test_mover_without_a_second_key_is_skipped():
    lvl = _mover_level()
    mover = [a for a in lvl.actors if emit.is_mover(a)][0]
    mover.indexed.pop("KeyPos", None)
    assert emit.build_movers(lvl, convert.Space()) == []



# ---- brush placement and facing, as Unity will see it ----------------------

def _cube(half=10.0, **props):
    """An outward-wound cube brush, as UnrealEd's cube builder makes one."""
    h = half
    faces = [
        [(-h, -h, -h), (-h, -h, h), (-h, h, h), (-h, h, -h)],
        [(h, -h, -h), (h, h, -h), (h, h, h), (h, -h, h)],
        [(-h, -h, -h), (h, -h, -h), (h, -h, h), (-h, -h, h)],
        [(-h, h, -h), (-h, h, h), (h, h, h), (h, h, -h)],
        [(-h, -h, -h), (-h, h, -h), (h, h, -h), (h, -h, -h)],
        [(-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h)],
    ]
    actor = t3d.Actor(cls="Brush", name="Cube", props=dict(props))
    actor.polygons = [t3d.Polygon(texture="T", verts=f) for f in faces]
    level = t3d.Level()
    level.actors.append(actor)
    return level


def _unity_triangles(obj):
    """Triangles as Unity's OBJ importer builds them: ``(centroid, front)``.

    Checked against Unity 6: the importer negates X, and keeps the side the
    file's right-handed normal pointed to — mirrored along with the vertices.
    """
    verts = [tuple(float(c) for c in l.split()[1:4])
             for l in obj.splitlines() if l.startswith("v ")]
    out = []
    for line in obj.splitlines():
        if not line.startswith("f "):
            continue
        a, b, c = (verts[int(t.split("/")[0]) - 1] for t in line.split()[1:4])
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2],
             u[0] * v[1] - u[1] * v[0])
        centroid = [(a[i] + b[i] + c[i]) / 3 for i in range(3)]
        out.append(((-centroid[0], centroid[1], centroid[2]), (-n[0], n[1], n[2])))
    return out


def _facing(obj, centre=(0.0, 0.0, 0.0)):
    """How many triangles face away from ``centre`` (Unity space), and how many towards it."""
    out = inward = 0
    for centroid, front in _unity_triangles(obj):
        d = sum(front[i] * (centroid[i] - centre[i]) for i in range(3))
        out += d > 0
        inward += d < 0
    return out, inward


def test_added_brush_is_seen_from_outside():
    obj = emit.build_obj(_cube(CsgOper="CSG_Add"), convert.Space(1.0))
    assert _facing(obj) == (12, 0)


def test_subtracted_brush_is_seen_from_inside():
    """A subtracted brush is a room: its walls must face the player in it."""
    obj = emit.build_obj(_cube(CsgOper="CSG_Subtract"), convert.Space(1.0))
    assert _facing(obj) == (0, 12)


def test_binary_csg_numbers_are_understood():
    obj = emit.build_obj(_cube(CsgOper="2"), convert.Space(1.0))
    assert _facing(obj) == (0, 12)


def test_negative_scale_does_not_turn_a_brush_inside_out():
    """Most UT brushes carry MainScale Z=-1, which reverses their vertex order."""
    mirrored = "(Scale=(X=1,Y=1,Z=-1),SheerRate=0,SheerAxis=5)"
    added = emit.build_obj(_cube(CsgOper="1", MainScale=mirrored), convert.Space(1.0))
    room = emit.build_obj(_cube(CsgOper="2", MainScale=mirrored), convert.Space(1.0))
    assert _facing(added) == (12, 0)
    assert _facing(room) == (0, 12)


def test_normals_agree_with_the_side_that_renders():
    obj = emit.build_obj(_cube(CsgOper="CSG_Subtract", Rotation="(Yaw=8192)"),
                         convert.Space(1.0))
    normals = [tuple(float(c) for c in l.split()[1:4])
               for l in obj.splitlines() if l.startswith("vn ")]
    faces = [l for l in obj.splitlines() if l.startswith("f ")]
    for line, (_, front) in zip(faces, _unity_triangles(obj)):
        n = normals[int(line.split()[1].split("/")[-1]) - 1]
        # Unity negates normals' X along with positions.
        assert (-n[0]) * front[0] + n[1] * front[1] + n[2] * front[2] > 0


def test_mesh_lands_where_scene_json_puts_actors():
    """Unity mirrors X on import; the file pre-mirrors so the two agree."""
    level = _cube(CsgOper="CSG_Add", Location="(X=0,Y=500,Z=0)")
    sp = convert.Space(1.0)
    centroids = [c for c, _ in _unity_triangles(emit.build_obj(level, sp))]
    expected = sp.point((0.0, 500.0, 0.0))
    for i in range(3):
        mean = sum(c[i] for c in centroids) / len(centroids)
        assert abs(mean - expected[i]) < 1e-6, (i, mean, expected)


def test_prepivot_is_applied_before_placement():
    """UnrealEd subtracts PrePivot before scaling and rotating a brush."""
    level = _cube(CsgOper="CSG_Add", Location="(X=0,Y=0,Z=100)",
                  PrePivot="(X=0,Y=0,Z=-50)")
    zs = [p[2] for _, world in emit.brush_world_polygons(level.actors[0])
          for p in world]
    assert (min(zs), max(zs)) == (140.0, 160.0)


def test_builder_brush_is_not_level_geometry():
    """The red builder brush is left at CSG_Active; UT never builds it."""
    for op in ({}, {"CsgOper": "0"}, {"CsgOper": "CSG_Active"}):
        assert emit.build_obj(_cube(**op), convert.Space(1.0)).count("\nv ") == 0


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
