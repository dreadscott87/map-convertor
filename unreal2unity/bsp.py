"""Read a level's BSP so zones become real volumes.

Unreal Engine 1 partitions a level into **zones** — water, slime, pain, fog,
per-zone gravity, and which sky each region sees. Which zone a point is in is
decided by the level ``UModel``'s BSP tree, so none of it can be recovered from
brushes alone: a brush tells you what was carved, not what the carving produced.

``UModel`` layout for UE1 (package versions 60-69), after ``UPrimitive``'s
properties, bounding box and bounding sphere::

    INDEX  count, then count * FVector        Vectors   (plane normals + texture axes)
    INDEX  count, then count * FVector        Points
    INDEX  count, then count * FBspNode       Nodes
    INDEX  count, then count * FBspSurf       Surfs
    INDEX  count, then count * FVert          Verts
    INT    NumSharedSides
    INT    NumZones, then NumZones * FZoneProperties

``FBspNode`` is ``FPlane`` (4 floats), ``QWORD ZoneMask``, ``BYTE NodeFlags``,
``INDEX iVertPool, iSurf``, two child indices, ``INDEX iPlane``, ``INDEX
iCollisionBound, iRenderBound``, ``BYTE iZone[2]``, ``BYTE NumVertices``,
``INT iLeaf[2]``.

``FZoneProperties`` is ``INDEX ZoneActor``, ``QWORD Connectivity``, ``QWORD
Visibility``.

**Traversal.** Both ``iChild`` and ``iZone`` are indexed by
``IsFront = (distance >= 0)`` — element 1 in front of the plane, element 0
behind. Descend until the chosen child is ``INDEX_NONE``; the zone is the
current node's ``iZone[IsFront]``.

This is verifiable without any external reference: every actor's
``FPointRegion`` already stores the zone the engine computed for it, so pushing
each actor's location through the tree must reproduce it. Across CTF-Face and
DM-Crono that agrees for **1855 of 1859** actors.
"""

from __future__ import annotations

import struct

MAX_ZONES = 64

# ZoneInfo properties worth carrying into Unity. Anything absent from a saved
# actor equals the class default, so a missing key means "default", not zero.
ZONE_PROPERTIES = (
    "ZoneName", "ZoneGravity", "ZoneFluidFriction", "ZoneTerminalVelocity",
    "ZoneGroundFriction", "bWaterZone", "bPainZone", "bFogZone", "bNoInventory",
    "bMoveProjectiles", "bReverbZone", "DamagePerSec", "DamageType",
    "AmbientBrightness", "AmbientHue", "AmbientSaturation",
    "FogColor", "FogDistance", "ViewFog", "SkyZone", "ZoneFluid",
)


class Node:
    __slots__ = ("plane", "child", "zone", "surf", "vert_pool", "n_verts")

    def __init__(self, plane, child, zone, surf, vert_pool, n_verts):
        self.plane = plane          # (nx, ny, nz, w); the plane is n·p == w
        self.child = child          # (behind, front), -1 for none
        self.zone = zone            # (behind, front)
        self.surf = surf
        self.vert_pool = vert_pool
        self.n_verts = n_verts


class Bsp:
    """A parsed level BSP: nodes, the zone table, and point classification."""

    def __init__(self, nodes, zones, shared_sides=0, polys_ref=0):
        self.nodes = nodes
        self.zones = zones          # list of {"actor", "connectivity", "visibility"}
        self.shared_sides = shared_sides
        # The UPolys this model was built from. For a mover this is its
        # brushwork; for the level model it is the CSG source.
        self.polys_ref = polys_ref

    def __bool__(self):
        return bool(self.nodes)

    def zone_of(self, point) -> int:
        """Zone index containing a world-space point (Unreal units)."""
        if not self.nodes:
            return 0
        index = 0
        while True:
            node = self.nodes[index]
            nx, ny, nz, w = node.plane
            side = 1 if (nx * point[0] + ny * point[1] + nz * point[2] - w) >= 0 else 0
            child = node.child[side]
            if child < 0 or child >= len(self.nodes):
                return node.zone[side]
            index = child

    def leaf_cells(self, wanted=None, max_cells=4000):
        """Convex cells of the tree, as ``(zone, [(plane, side), ...])``.

        Each cell is the intersection of the half-spaces along its root-to-leaf
        path, which is what makes a zone's volume reconstructible: a zone is the
        union of its cells. ``wanted`` restricts the walk to a set of zone
        indices, which keeps the work proportional to the zones actually needed
        rather than to the whole tree.
        """
        if not self.nodes:
            return []
        cells = []
        stack = [(0, ())]
        while stack:
            index, constraints = stack.pop()
            if len(cells) >= max_cells:
                break
            node = self.nodes[index]
            for side in (0, 1):
                # A half-space: side 1 keeps n·p >= w, side 0 keeps n·p <= w.
                path = constraints + ((node.plane, side),)
                child = node.child[side]
                if 0 <= child < len(self.nodes):
                    stack.append((child, path))
                else:
                    zone = node.zone[side]
                    if wanted is None or zone in wanted:
                        cells.append((zone, path))
        return cells


def cell_vertices(constraints, bounds, epsilon=0.5):
    """Corner points of one convex cell, clipped to ``bounds``.

    A cell is an intersection of half-spaces with no explicit geometry, so its
    corners are recovered by intersecting every triple of bounding planes and
    keeping the points that satisfy all the others. The level's bounding box is
    added as six extra planes, because a cell near the root is otherwise
    unbounded.

    ``epsilon`` tolerates the floating-point slop in the stored planes; without
    it, points exactly on a boundary get rejected and cells come out empty.
    """
    (min_x, min_y, min_z), (max_x, max_y, max_z) = bounds
    planes = [(n[0], n[1], n[2], w, side) for (n0, n1, n2, w), side in
              (((p[0], p[1], p[2], p[3]), s) for p, s in constraints)
              for n in [(n0, n1, n2)]]
    # Box faces, as half-spaces keeping the interior.
    planes += [(1.0, 0.0, 0.0, max_x, 0), (1.0, 0.0, 0.0, min_x, 1),
               (0.0, 1.0, 0.0, max_y, 0), (0.0, 1.0, 0.0, min_y, 1),
               (0.0, 0.0, 1.0, max_z, 0), (0.0, 0.0, 1.0, min_z, 1)]

    def satisfied(point):
        for nx, ny, nz, w, side in planes:
            d = nx * point[0] + ny * point[1] + nz * point[2] - w
            if (d < -epsilon) if side else (d > epsilon):
                return False
        return True

    points = []
    count = len(planes)
    for i in range(count):
        a = planes[i]
        for j in range(i + 1, count):
            b = planes[j]
            for k in range(j + 1, count):
                c = planes[k]
                # Solve the 3x3 system by Cramer's rule.
                det = (a[0] * (b[1] * c[2] - b[2] * c[1])
                       - a[1] * (b[0] * c[2] - b[2] * c[0])
                       + a[2] * (b[0] * c[1] - b[1] * c[0]))
                if abs(det) < 1e-8:
                    continue
                ax, ay, az, aw = a[0], a[1], a[2], a[3]
                bx, by, bz, bw = b[0], b[1], b[2], b[3]
                cx, cy, cz, cw = c[0], c[1], c[2], c[3]
                x = (aw * (by * cz - bz * cy) - ay * (bw * cz - bz * cw)
                     + az * (bw * cy - by * cw)) / det
                y = (ax * (bw * cz - bz * cw) - aw * (bx * cz - bz * cx)
                     + az * (bx * cw - bw * cx)) / det
                z = (ax * (by * cw - bw * cy) - ay * (bx * cw - bw * cx)
                     + aw * (bx * cy - by * cx)) / det
                p = (x, y, z)
                if satisfied(p):
                    points.append(p)
    return points


def cell_bounds(constraints, bounds):
    """Axis-aligned bounds of one cell, or ``None`` if it is empty/degenerate."""
    points = cell_vertices(constraints, bounds)
    if len(points) < 4:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    box = ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))
    if any(box[1][i] - box[0][i] < 1.0 for i in range(3)):
        return None                       # flat: a sliver between coplanar splits
    return box


def _skip_array(reader, element_bytes):
    count = reader.index()
    reader.p += count * element_bytes
    return count


def parse(pkg, model) -> Bsp:
    """Parse a level ``UModel`` export into a :class:`Bsp`."""
    end = model["offset"] + model["size"]
    r = pkg._body(model)
    pkg._skip_properties(r, end)
    # UPrimitive: bounding box (2 vectors + validity byte) then bounding sphere.
    r.vec(); r.vec(); r.u8(); r.vec(); r.f32()

    _skip_array(r, 12)                                  # Vectors
    _skip_array(r, 12)                                  # Points

    nodes = []
    for _ in range(r.index()):
        plane = struct.unpack_from("<4f", pkg.data, r.p)
        r.p += 16 + 8                                   # plane, ZoneMask
        r.u8()                                          # NodeFlags
        vert_pool = r.index()
        surf = r.index()
        child0 = r.index()
        child1 = r.index()
        r.index()                                       # iPlane (coplanar chain)
        r.index(); r.index()                            # collision / render bounds
        zone0 = r.u8(); zone1 = r.u8()
        n_verts = r.u8()
        r.i32(); r.i32()                                # iLeaf[2]
        nodes.append(Node(plane, (child0, child1), (zone0, zone1),
                          surf, vert_pool, n_verts))

    for _ in range(r.index()):                          # Surfs
        r.index(); r.u32()
        for _ in range(6):
            r.index()
        r.i16(); r.i16()
        r.index()

    for _ in range(r.index()):                          # Verts
        r.index(); r.index()

    shared_sides = r.i32()
    zone_count = r.i32()
    zones = []
    if 0 <= zone_count <= MAX_ZONES:
        for _ in range(zone_count):
            actor = r.index()
            connectivity = struct.unpack_from("<Q", pkg.data, r.p)[0]; r.p += 8
            visibility = struct.unpack_from("<Q", pkg.data, r.p)[0]; r.p += 8
            zones.append({"actor": actor, "actor_name": pkg.object_name(actor),
                          "connectivity": connectivity, "visibility": visibility})

    # Polys follows the zone table. In an *empty* model (a plain brush) the
    # arrays above occupy a fixed 13 bytes, which is the shortcut
    # unr.Package.model_polys_ref takes; a populated model — every Mover has
    # one — has to be walked to get here.
    polys_ref = 0
    try:
        polys_ref = r.index()
    except (IndexError, struct.error):
        polys_ref = 0
    return Bsp(nodes, zones, shared_sides, polys_ref)


# Zone classes and flags that mean something at runtime, and so are worth
# turning into a Unity trigger volume. A plain named ZoneInfo (CTF-Face's
# "Red Base") gets reported but needs no collider.
_GAMEPLAY_FLAGS = ("bWaterZone", "bPainZone", "bFogZone", "bMoveProjectiles")
_GAMEPLAY_CLASSES = ("water", "slime", "lava", "pain", "tar", "nitrogen")


def is_gameplay_zone(actor) -> bool:
    if actor is None:
        return False
    cls = actor.cls.lower()
    if any(word in cls for word in _GAMEPLAY_CLASSES):
        return True
    return any(actor.props.get(flag, "False").strip().lower() == "true"
               for flag in _GAMEPLAY_FLAGS)


def describe_zones(tree, level, world_bounds, max_cells_per_zone=400) -> list:
    """Summarise each zone: its actor, properties, and volume where it matters.

    Volumes are only computed for zones that do something at runtime — water,
    slime, pain, fog. Every zone in a level is a BSP region, and the playable
    one can be thousands of cells; emitting those would bloat the scene for no
    benefit, since the level mesh already describes that space.
    """
    by_name = {}
    for actor in level.actors:
        by_name.setdefault(actor.name, actor)

    wanted = set()
    described = []
    for index, zone in enumerate(tree.zones):
        actor = by_name.get(zone["actor_name"] or "")
        entry = {
            "index": index,
            "actor": zone["actor_name"] or None,
            "class": actor.cls if actor else None,
            "connectivity": zone["connectivity"],
        }
        if actor is not None:
            props = {k: actor.props[k] for k in ZONE_PROPERTIES if k in actor.props}
            if props:
                entry["properties"] = props
        if is_gameplay_zone(actor):
            wanted.add(index)
            entry["gameplay"] = True
        described.append(entry)

    if wanted:
        cells = tree.leaf_cells(wanted=wanted)
        volumes = {}
        for zone_index, constraints in cells:
            bucket = volumes.setdefault(zone_index, [])
            if len(bucket) >= max_cells_per_zone:
                continue
            box = cell_bounds(constraints, world_bounds)
            if box is not None:
                bucket.append(box)
        for entry in described:
            boxes = volumes.get(entry["index"])
            if boxes:
                entry["volumes"] = boxes
    return described


def parse_level(pkg):
    """Parse the biggest ``Model`` in a package — the level's CSG BSP.

    Returns an empty :class:`Bsp` rather than raising: plenty of packages have
    no level model, and a missing BSP should cost zones, not the conversion.
    """
    models = [e for e in pkg.exports if pkg.class_name(e) == "Model"]
    if not models:
        return Bsp([], [])
    try:
        return parse(pkg, max(models, key=lambda e: e["size"]))
    except (IndexError, struct.error, ValueError):
        return Bsp([], [])
