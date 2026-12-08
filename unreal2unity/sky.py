"""Separate a level's skybox from its playable geometry, the way UT does.

Unreal Engine 1 does not use a cubemap. The sky is a **real room** built out of
brushes, sitting somewhere far from the playable space, with a ``SkyZoneInfo``
actor inside it. At render time the engine draws that room first, from the
``SkyZoneInfo``'s position, using the player camera's *rotation* but not its
*position* — so the sky moves when you turn but never when you walk. Surfaces
flagged ``PF_FakeBackdrop`` are the windows: instead of a texture, they show
whatever the sky camera drew.

Welding all of that into one mesh (as this converter used to) means the sky room
is a giant box swallowing the level. This module tells the two apart:

* the sky room is the brush whose bounding box **encloses** a ``SkyZoneInfo``;
* anything else overlapping that box is sky decoration (clouds, distant
  cities, moons) and belongs with it;
* everything else is playable geometry.

Unity's equivalent of UE1's setup is a second camera on its own layer with
``depth`` below the main one, whose rotation is copied from the main camera —
see the ``SkyCamera`` the Unity importer builds.
"""

from __future__ import annotations

# Unreal PolyFlags. Only the ones this converter acts on are named.
PF_INVISIBLE = 0x00000001
PF_MASKED = 0x00000002
PF_TRANSLUCENT = 0x00000004
PF_NOT_SOLID = 0x00000008
PF_FAKE_BACKDROP = 0x00000080
PF_MODULATED = 0x00000040
PF_TWO_SIDED = 0x00000100
PF_AUTO_U_PAN = 0x00000200
PF_AUTO_V_PAN = 0x00000400
PF_UNLIT = 0x00400000
PF_PORTAL = 0x04000000
PF_MIRRORED = 0x08000000

# Faces that should never reach the Unity mesh: invisible collision hulls and
# zone portals are editor/engine constructs, and fake-backdrop faces are holes
# onto the sky rather than surfaces in their own right.
HIDDEN_FLAGS = PF_INVISIBLE | PF_PORTAL | PF_FAKE_BACKDROP

# Inside the sky room itself a fake-backdrop face would be meaningless (there is
# no further sky behind the sky), so only the engine constructs are dropped.
SKY_HIDDEN_FLAGS = PF_INVISIBLE | PF_PORTAL


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _contains(lo, hi, point, margin=1.0):
    return all(lo[i] - margin <= point[i] <= hi[i] + margin for i in range(3))


def _overlaps(a, b):
    (alo, ahi), (blo, bhi) = a, b
    return all(alo[i] <= bhi[i] and blo[i] <= ahi[i] for i in range(3))


def brush_bounds(actor, world_points):
    """World-space bounding box of one brush, or ``None`` if it has no geometry."""
    if not world_points:
        return None
    return _bbox(world_points)


def find_sky_zones(level, bounds_by_actor) -> list:
    """Locate each sky room and the brushes that belong to it.

    ``bounds_by_actor`` maps ``id(actor)`` to a world-space bounding box, as
    produced by :func:`unreal2unity.emit.brush_world_bounds`.

    Returns a list of zones, each ``{"name", "origin", "brushes"}`` where
    ``brushes`` is a set of ``id(actor)``. Returns ``[]`` for levels with no
    ``SkyZoneInfo`` — plenty of maps have no sky at all.
    """
    zones = []
    brushes = [(a, bounds_by_actor.get(id(a)))
               for a in level.by_class("Brush")]
    brushes = [(a, b) for a, b in brushes if b is not None]

    for info in level.by_class("SkyZoneInfo"):
        origin = info.vec("Location")
        # The room is the *smallest* brush enclosing the marker: a sky room is
        # a single box, but a huge distant backdrop brush could also contain
        # the point, and picking that would drag half the level along.
        candidates = [(a, b) for a, b in brushes if _contains(b[0], b[1], origin)]
        if not candidates:
            continue

        def volume(item):
            lo, hi = item[1]
            return (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])

        room_actor, room_box = min(candidates, key=volume)
        members = {id(room_actor)}
        for a, b in brushes:
            if _overlaps(room_box, b):
                members.add(id(a))
        zones.append({
            "name": info.name,
            "origin": origin,
            "brushes": members,
            "high_detail": info.props.get("bHighDetail", "False").strip().lower() == "true",
        })
    return zones


def select_sky(zones, prefer_high_detail=True):
    """Index of the sky zone UT would use, or ``None``.

    There is no per-zone sky mapping in UE1, despite ``ZoneInfo.SkyZone``
    existing: no shipped UT99 map serialises that property, and every
    ``ZoneInfo`` runs the same ``LinkToSkybox()`` at ``PreBeginPlay``::

        foreach AllActors( class 'SkyZoneInfo', TempSkyZone, '' )
            SkyZone = TempSkyZone;
        foreach AllActors( class 'SkyZoneInfo', TempSkyZone, '' )
            if( TempSkyZone.bHighDetail == Level.bHighDetailMode )
                SkyZone = TempSkyZone;

    So every zone shares one sky, and the choice is by *detail level*: the last
    sky whose ``bHighDetail`` matches the level's detail mode, falling back to
    the last sky of any kind. Maps that ship two skies pair a detailed one with
    a cut-down one — all eleven such maps in UT99 do exactly that.

    ``prefer_high_detail`` defaults to True because a conversion is not
    bandwidth-constrained the way a 1999 renderer was; the maps' stored
    ``bHighDetailMode`` is False, which would pick the reduced sky.
    """
    if not zones:
        return None
    chosen = len(zones) - 1                      # "last of any kind"
    for i, zone in enumerate(zones):
        if zone.get("high_detail", False) == prefer_high_detail:
            chosen = i                           # later matches win, as in UT
    return chosen


def split(level, bounds_by_actor) -> tuple:
    """Return ``(zones, sky_actor_ids)`` for a level.

    ``sky_actor_ids`` is the union over all zones, so callers can filter the
    playable mesh with a single membership test.
    """
    zones = find_sky_zones(level, bounds_by_actor)
    sky_ids = set()
    for zone in zones:
        sky_ids |= zone["brushes"]
    return zones, sky_ids
