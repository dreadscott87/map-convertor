"""Tests for BSP zone decoding.

The traversal convention (which child and which zone belong to the front of a
plane) is the part most easily got backwards, so it is pinned with a hand-built
tree whose answers are obvious by inspection.

If ``UNREAL2UNITY_TEST_UNR`` names a real package, the last test runs the check
that validated this code in the first place: every actor's ``FPointRegion``
already records the zone the engine computed, so pushing each actor's location
through the tree must reproduce it.

Run with: ``python -m pytest`` (or ``python tests/test_bsp.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import bsp  # noqa: E402
from unreal2unity.t3d import Actor, Level  # noqa: E402

WORLD = ((-100.0, -100.0, -100.0), (100.0, 100.0, 100.0))


def _tree():
    """One split on x=0: zone 2 in front (x>=0), zone 1 behind."""
    node = bsp.Node(plane=(1.0, 0.0, 0.0, 0.0), child=(-1, -1), zone=(1, 2),
                    surf=-1, vert_pool=0, n_verts=0)
    return bsp.Bsp([node], [
        {"actor": 0, "actor_name": None, "connectivity": 1, "visibility": 0},
        {"actor": 0, "actor_name": None, "connectivity": 2, "visibility": 0},
        {"actor": 0, "actor_name": None, "connectivity": 4, "visibility": 0},
    ])


def test_front_of_plane_uses_zone_index_one():
    """iChild and iZone are both indexed by (distance >= 0)."""
    tree = _tree()
    assert tree.zone_of((10.0, 0.0, 0.0)) == 2      # in front
    assert tree.zone_of((-10.0, 0.0, 0.0)) == 1     # behind
    assert tree.zone_of((0.0, 0.0, 0.0)) == 2       # exactly on it counts as front


def test_traversal_descends_into_children():
    root = bsp.Node((1.0, 0.0, 0.0, 0.0), (-1, 1), (1, 0), -1, 0, 0)
    right = bsp.Node((0.0, 0.0, 1.0, 0.0), (-1, -1), (3, 4), -1, 0, 0)
    tree = bsp.Bsp([root, right], [])
    assert tree.zone_of((-5.0, 0.0, 0.0)) == 1      # behind root, no child
    assert tree.zone_of((5.0, 0.0, 5.0)) == 4       # front of root, front of child
    assert tree.zone_of((5.0, 0.0, -5.0)) == 3      # front of root, behind child


def test_empty_tree_is_all_zone_zero():
    tree = bsp.Bsp([], [])
    assert not tree
    assert tree.zone_of((1.0, 2.0, 3.0)) == 0


def test_leaf_cells_cover_both_sides():
    cells = _tree().leaf_cells()
    assert len(cells) == 2
    assert {zone for zone, _ in cells} == {1, 2}
    assert all(len(path) == 1 for _, path in cells)


def test_leaf_cells_can_be_restricted_to_wanted_zones():
    cells = _tree().leaf_cells(wanted={2})
    assert len(cells) == 1 and cells[0][0] == 2


def test_cell_bounds_recovers_the_half_space():
    """The front cell of x>=0 clipped to the world box is the +x half."""
    cells = {zone: path for zone, path in _tree().leaf_cells()}
    box = bsp.cell_bounds(cells[2], WORLD)
    assert box is not None
    (lo, hi) = box
    assert abs(lo[0] - 0.0) < 1e-3, lo
    assert abs(hi[0] - 100.0) < 1e-3
    assert abs(lo[1] + 100.0) < 1e-3 and abs(hi[1] - 100.0) < 1e-3


def test_cell_bounds_rejects_a_degenerate_slab():
    """Two opposed planes 0 apart enclose nothing usable."""
    plane = (1.0, 0.0, 0.0, 0.0)
    constraints = ((plane, 1), (plane, 0))      # x >= 0 and x <= 0
    assert bsp.cell_bounds(constraints, WORLD) is None


def test_gameplay_zone_detection():
    water = Actor(cls="WaterZone", name="w")
    pain = Actor(cls="ZoneInfo", name="p", props={"bPainZone": "True"})
    named = Actor(cls="ZoneInfo", name="n", props={"ZoneName": "Red Base"})
    off = Actor(cls="ZoneInfo", name="o", props={"bPainZone": "False"})
    assert bsp.is_gameplay_zone(water)
    assert bsp.is_gameplay_zone(pain)
    assert not bsp.is_gameplay_zone(named)
    assert not bsp.is_gameplay_zone(off)
    assert not bsp.is_gameplay_zone(None)


def test_describe_zones_only_gives_volumes_to_gameplay_zones():
    tree = _tree()
    tree.zones = [
        {"actor": 0, "actor_name": None, "connectivity": 1, "visibility": 0},
        {"actor": 1, "actor_name": "Named", "connectivity": 2, "visibility": 0},
        {"actor": 2, "actor_name": "Slime", "connectivity": 4, "visibility": 0},
    ]
    level = Level()
    level.actors.append(Actor(cls="ZoneInfo", name="Named",
                              props={"ZoneName": "Red Base"}))
    level.actors.append(Actor(cls="SlimeZone", name="Slime",
                              props={"DamagePerSec": "90"}))
    described = bsp.describe_zones(tree, level, WORLD)
    by_index = {z["index"]: z for z in described}
    assert by_index[1]["properties"] == {"ZoneName": "Red Base"}
    assert "volumes" not in by_index[1], "a merely named zone needs no collider"
    assert by_index[2].get("gameplay") is True
    assert by_index[2]["volumes"], "a slime zone must produce a volume"


def test_real_package_zone_check():
    """The check that validated the decode: BSP zone == recorded PointRegion."""
    path = os.environ.get("UNREAL2UNITY_TEST_UNR")
    if not path or not os.path.exists(path):
        return
    from unreal2unity import unr

    with open(path, "rb") as fh:
        data = fh.read()
    pkg = unr.Package(data)
    tree = bsp.parse_level(pkg)
    if not tree:
        return

    def recorded_zone(export):
        r = pkg._body(export)
        stop = export["offset"] + export["size"]
        while r.p < stop:
            ni = r.index()
            if not (0 <= ni < len(pkg.names)) or pkg.name(ni) == "None":
                return None
            info = r.u8()
            ptype = info & 0x0F
            sz = (info >> 4) & 0x07
            sname = pkg.name(r.index()) if ptype == 10 else None
            size = (1, 2, 4, 12, 16)[sz] if sz < 5 else (
                r.u8() if sz == 5 else (r.u16() if sz == 6 else r.u32()))
            if (info & 0x80) and ptype != 3:
                b = r.u8()
                if (b & 0x80) and (b & 0xC0) == 0x80:
                    r.u8()
                elif b & 0x80:
                    r.p += 3
            start = r.p
            if pkg.name(ni) == "Region" and sname == "PointRegion" and size == 6:
                r.index(); r.i32()
                return r.u8()
            r.p = start + size
        return None

    level = unr.parse(data)
    by_name = {a.name: a for a in level.actors}
    agree = total = 0
    for export in pkg.exports:
        if pkg.class_name(export) in ("Model", "Polys"):
            continue
        actor = by_name.get(pkg.name(export["name"]))
        if actor is None or "Location" not in actor.props:
            continue
        zone = recorded_zone(export)
        if zone is None:
            continue
        total += 1
        if tree.zone_of(actor.vec("Location")) == zone:
            agree += 1
    assert total > 100, f"only {total} actors carried a zone"
    ratio = agree / total
    assert ratio > 0.97, f"only {agree}/{total} actors agree ({ratio:.1%})"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
