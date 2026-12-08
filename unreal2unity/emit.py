"""Turn a parsed :class:`~unreal2unity.t3d.Level` into Unity-ready artefacts.

Two outputs:

* ``scene.json`` — an engine-agnostic manifest of everything that is *placed*
  in the level: lights, player starts, teleporters and pickups, all in Unity
  coordinates (metres, Y-up). The bundled Unity editor importer reads this.
* ``geometry.obj`` — the level's CSG brushwork welded into a single mesh, also
  in Unity coordinates, ready to drop into a project or re-import.
"""

from __future__ import annotations

import re

from . import convert
from .t3d import Actor, Level

# Actor classes we treat as gameplay pickups worth carrying across. Anything
# ending in these substrings (case-insensitive) is captured generically so the
# tool stays useful across the whole UT item set without an exhaustive list.
_PICKUP_HINTS = (
    "ammo", "box", "pack", "rifle", "cannon", "launcher", "eightball",
    "damage", "armor", "armour", "belt", "pads", "vial", "health", "core",
    "stealth", "boots", "shieldbelt", "weapon",
)

_SCALE_RE = re.compile(r"Scale=\(([^)]*)\)")

# PF_TwoSided: UT drew these from both sides, so the mesh needs both.
_PF_TWO_SIDED = 0x00000100

# ECsgOper. A .unr stores the number, a .t3d the name.
_CSG_ACTIVE = ("0", "csg_active")
_CSG_SUBTRACT = ("2", "csg_subtract")


def obj_xyz(p) -> tuple:
    """A Unity-space point or direction as an OBJ file must spell it.

    OBJ is right-handed, so Unity's importer negates X on the way in. Writing
    X already negated lands every vertex where ``scene.json`` puts the actors.
    The mirror also flips winding, which is why every face list reverses.
    """
    return (-p[0], p[1], p[2])


def is_builder_brush(actor: Actor) -> bool:
    """UnrealEd's red builder brush: a tool, not level geometry.

    It is the one ``Brush`` left at ``CSG_Active`` — exactly one per map across
    all 84 shipped UT99 levels. Movers leave ``CsgOper`` unset too, but they
    are their own class.
    """
    op = actor.props.get("CsgOper", "0").strip().lower()
    return actor.cls.lower() == "brush" and op in _CSG_ACTIVE


def _newell(points):
    """Unnormalised polygon normal, right-handed in whatever space ``points`` are."""
    n = [0.0, 0.0, 0.0]
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    return n


def _scale_of(actor: Actor, key: str):
    raw = actor.props.get(key, "")
    m = _SCALE_RE.search(raw)
    axes = {"X": 1.0, "Y": 1.0, "Z": 1.0}
    if m:
        for a, v in re.findall(r"([XYZ])=(-?[0-9.eE+]+)", m.group(1), re.IGNORECASE):
            axes[a.upper()] = float(v)
    return (axes["X"], axes["Y"], axes["Z"])


def _is_pickup(cls: str) -> bool:
    c = cls.lower()
    return any(h in c for h in _PICKUP_HINTS)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def polygon_uvs(poly, width: int, height: int) -> list:
    """UV coordinates for one polygon's vertices.

    Unreal gives each face two texture axes in brush space. Projecting a
    vertex (relative to the face's ``origin``) onto them yields its position
    along the texture in **texels**; ``pan_u``/``pan_v`` shift that, and
    dividing by the texture's pixel size normalises it::

        u = (dot(vertex - origin, tex_u) + pan_u) / width
        v = (dot(vertex - origin, tex_v) + pan_v) / height

    V is negated because Unreal's texture V axis runs downwards while OBJ and
    Unity run upwards. Values intentionally fall outside 0..1 — that is how
    Unreal tiles a texture across a large surface.
    """
    origin = poly.origin
    out = []
    for v in poly.verts:
        rel = (v[0] - origin[0], v[1] - origin[1], v[2] - origin[2])
        u = (_dot(rel, poly.tex_u) + poly.pan_u) / float(width or 1)
        w = (_dot(rel, poly.tex_v) + poly.pan_v) / float(height or 1)
        out.append((u, -w))
    return out


def material_name(texture: str) -> str:
    """OBJ material name for a texture. Untextured faces still need one.

    Every ``usemtl`` must have a matching ``newmtl`` in the ``.mtl``: Unity's
    OBJ importer abandons material assignment for the *entire* mesh if it meets
    a material it cannot resolve, silently collapsing the model to a single
    default material. So the placeholder name is public, and callers building
    the material library use it to enumerate what they must define.
    """
    return texture or "untextured"


def surface_flags(level: Level) -> dict:
    """Which Unreal surface flags each material is used with.

    A texture's appearance in UE1 is not the texture alone: the *surface* says
    whether it is translucent, two-sided, unlit, modulated or scrolling. Those
    live in PolyFlags, so the same texture can be glass on one face and solid on
    another. The flags are OR-ed per material, which matches how a single Unity
    material has to serve every face using it.
    """
    from . import sky as sky_mod
    merged = {}
    for actor in level.actors:
        for poly in actor.polygons:
            name = material_name(poly.texture)
            merged[name] = merged.get(name, 0) | poly.flags
    out = []
    for name, flags in sorted(merged.items()):
        entry = {"material": name}
        if flags & sky_mod.PF_TRANSLUCENT:
            entry["translucent"] = True
        if flags & sky_mod.PF_MODULATED:
            entry["modulated"] = True
        if flags & sky_mod.PF_TWO_SIDED:
            entry["two_sided"] = True
        if flags & sky_mod.PF_UNLIT:
            entry["unlit"] = True
        if flags & sky_mod.PF_MASKED:
            entry["masked"] = True
        pan_u = bool(flags & sky_mod.PF_AUTO_U_PAN)
        pan_v = bool(flags & sky_mod.PF_AUTO_V_PAN)
        if pan_u or pan_v:
            # UT panned by a fixed rate per second in texture units.
            entry["scroll"] = [0.5 if pan_u else 0.0, 0.5 if pan_v else 0.0]
        if len(entry) > 1:
            out.append(entry)
    return out


def build_mtl(textures: dict, used) -> str:
    """An OBJ material library: one material per texture, pointing at its PNG."""
    lines = ["# Generated by unreal2unity",
             "# One material per Unreal texture; maps live in ./textures/"]
    for name in sorted(used):
        tex = textures.get(name)
        lines.append("")
        lines.append(f"newmtl {material_name(name)}")
        lines.append("Ka 1.000 1.000 1.000")
        lines.append("Kd 1.000 1.000 1.000")
        lines.append("Ks 0.000 0.000 0.000")
        lines.append("illum 1")
        if tex is not None:
            lines.append(f"map_Kd textures/{name}.png")
            if tex.masked:
                # Palette index 0 is transparent for masked textures.
                lines.append(f"map_d textures/{name}.png")
        lines.append("")
    return "\n".join(lines)


# UE1 ELightType — how a light behaves over time. Steady is the default and by
# far the most common; the rest pulse, blink or fade and are animated in Unity.
LT_STEADY = 0
LIGHT_KIND = {0: "point", 1: "point", 2: "point", 3: "point", 4: "spot",
              5: "point", 6: "point", 7: "point", 8: "point", 9: "spot"}
# UE1 ELightEffect — the spatial/temporal pattern. Only the ones that change
# a light's behaviour rather than its falloff shape are acted on.
LE_NONE = 0
LIGHT_EFFECT = {
    1: "torchwaver", 2: "firewaver", 3: "watershimmer", 4: "searchlight",
    5: "slowwave", 6: "fastwave", 7: "cloudcast", 8: "staticspot",
    9: "shock", 10: "disco", 11: "warp", 12: "spotlight", 13: "nonincidence",
    14: "shell", 15: "omniback", 16: "interference", 17: "cylinder",
    18: "rotor", 19: "unused",
}


# Mover classes and the properties that describe their motion.
MOVER_CLASSES = ("Mover", "GradualMover", "AttachMover", "ElevatorMover",
                 "LoopMover", "RotatingMover")


def is_mover(actor: Actor) -> bool:
    return "mover" in actor.cls.lower()


NAV_CLASSES = ("PathNode", "InventorySpot", "PlayerStart", "Teleporter",
               "LiftExit", "LiftCenter", "JumpSpot", "JumpDest", "DefensePoint",
               "AmbushPoint", "translocdest", "AlternatePath", "QueenDest",
               "WarpZoneMarker", "BlockedPath", "TranslocDest")


def build_navigation(level: Level, space: convert.Space) -> dict:
    """The bot navigation graph: waypoints and the links between them.

    Every NavigationPoint stores its reachable neighbours in ``Paths`` and
    ``upstreamPaths`` as *indices into the level's navigation list*, which is
    the order navigation actors appear in the package. Rebuilding that order
    turns the stored indices back into names.
    """
    nodes = [a for a in level.actors
             if a.cls in NAV_CLASSES or "Paths" in a.indexed or "Paths" in a.props]
    if not nodes:
        return {"nodes": [], "links": []}

    # UE1 numbers navigation points by their order in the level's actor list.
    order = {id(a): i for i, a in enumerate(nodes)}
    by_index = {i: a for a, i in ((a, order[id(a)]) for a in nodes)}

    def indices(actor, key):
        out = []
        raw = actor.props.get(key)
        if raw is not None:
            out.append(raw)
        out.extend(actor.indexed.get(key, {}).values())
        result = []
        for value in out:
            try:
                number = int(float(value))
            except (TypeError, ValueError):
                continue
            if number >= 0:
                result.append(number)
        return result

    out_nodes, links = [], []
    for actor in nodes:
        index = order[id(actor)]
        out_nodes.append({
            "index": index,
            "name": actor.name,
            "class": actor.cls,
            "pos": _round3(space.point(actor.vec("Location"))),
        })
        for target in indices(actor, "Paths"):
            if target in by_index and target != index:
                links.append([index, target])
    return {"nodes": out_nodes, "links": links}


# Actors that fire an Event, and so drive something else in the level.
TRIGGER_CLASSES = ("Trigger", "SpecialEvent", "Dispatcher", "Counter",
                   "ThingFactory", "TriggerLight", "Teleporter", "Kicker",
                   "RoundRobin", "TimedTrigger")

# UE1 ETriggerType — what sets a Trigger off.
TRIGGER_TYPE = {0: "PlayerProximity", 1: "AnyProximity", 2: "PawnProximity",
                3: "ClassProximity", 4: "AnyTouch", 5: "Shoot"}


def build_ambient_sounds(level: Level, space: convert.Space, sounds=None) -> list:
    """Placed sounds: what plays, where, how far it carries.

    ``SoundRadius`` is 0..255 across the level's scale rather than a distance,
    and ``SoundVolume`` and ``SoundPitch`` are also 0..255.
    """
    out = []
    for actor in level.actors:
        raw = actor.props.get("AmbientSound")
        if not raw:
            continue
        name = raw.strip().strip('"').rpartition(".")[2]
        if not name or name.lower() == "none":
            continue
        radius = actor.num("SoundRadius", 64)
        entry = {
            "name": actor.name,
            "class": actor.cls,
            "sound": name,
            "pos": _round3(space.point(actor.vec("Location"))),
            # UT's radius is a 0..255 scale; 25 UU per unit matches how it
            # sounded in game closely enough to be a sane default.
            "range": round(space.length(radius * 25.0) or 1.0, 3),
            "volume": round(actor.num("SoundVolume", 128) / 255.0, 3),
            "pitch": round(actor.num("SoundPitch", 64) / 64.0, 3),
        }
        if sounds is not None:
            found = sounds.get(name)
            entry["file"] = found.filename if found else ""
        out.append(entry)
    return out


def build_mesh_obj(mesh, space: convert.Space, name: str = "Decoration") -> str:
    """One decoded vertex mesh as an OBJ, in Unity coordinates.

    Mesh vertices are stored per animation frame and in mesh-local units; frame
    0 scaled by the mesh's own ``Scale`` and shifted by ``Origin`` is the still
    pose, which is what a static decoration needs. Faces index *wedges*, and a
    wedge pairs a vertex with its UV — so two faces meeting at a corner can
    carry different texture coordinates.
    """
    lines = [f"# Generated by unreal2unity — {mesh.package}.{mesh.name}",
             "# Coordinates: metres, Y-up, X negated for Unity's OBJ importer",
             f"o {name}"]
    verts, uvs, faces_by_material = [], [], {}

    for wedge_index, (vertex_index, u, v) in enumerate(mesh.wedges):
        if 0 <= vertex_index < len(mesh.verts):
            x, y, z = mesh.verts[vertex_index]
        else:
            x = y = z = 0
        # Origin is the mesh's pivot, in raw mesh units, and it is taken off
        # *before* Scale — not added after it. Adding it after put Botpack's
        # own pickups metres away from their own pivot (Flak2Pick 13.4 m,
        # BulletBoxM 4.5 m, Eight2Pick 3.9 m), so in Unity they hung out in
        # space and swept a huge circle when their actor rotated. Subtracting
        # it pre-scale brings every one of them back inside half a metre.
        point = ((x - mesh.origin[0]) * mesh.scale[0],
                 (y - mesh.origin[1]) * mesh.scale[1],
                 (z - mesh.origin[2]) * mesh.scale[2])
        px, py, pz = obj_xyz(space.point(point))
        verts.append(f"v {px:.5f} {py:.5f} {pz:.5f}")
        # UVs are bytes across the texture; V is flipped for Unity as elsewhere.
        uvs.append(f"vt {u / 255.0:.6f} {-(v / 255.0):.6f}")

    for a, b, c, material in mesh.faces:
        if max(a, b, c) >= len(mesh.wedges):
            continue
        texture = mesh.texture_for(material) or "untextured"
        # Stored order faces outward; the OBJ's X mirror flips it, so reverse.
        faces_by_material.setdefault(texture, []).append(
            f"f {c + 1}/{c + 1} {b + 1}/{b + 1} {a + 1}/{a + 1}")

    lines += verts + uvs
    for texture in sorted(faces_by_material):
        lines.append(f"usemtl {texture}")
        lines += faces_by_material[texture]
    lines.append("")
    return "\n".join(lines)


def build_decorations(level: Level, space: convert.Space, class_meshes) -> list:
    """Actors that draw a vertex mesh, with where and how they are drawn."""
    out = []
    for actor in level.actors:
        info = class_meshes.get(actor.cls)
        if not info:
            continue
        pitch, yaw, roll = actor.rotator()
        out.append({
            "name": actor.name,
            "class": actor.cls,
            "mesh": info["mesh"],
            "pos": _round3(space.point(actor.vec("Location"))),
            "yaw": round(convert.yaw_to_unity_deg(yaw), 2),
            "pitch": round((pitch / convert.ROT_FULL) * 360.0, 2),
            "roll": round((roll / convert.ROT_FULL) * 360.0, 2),
            "draw_scale": actor.num("DrawScale", info.get("draw_scale") or 1.0),
            "skin": actor.text("Skin") or info.get("skin", ""),
        })
    return out


def build_triggers(level: Level, space: convert.Space) -> list:
    """Actors that fire an ``Event``, and what they reach.

    UE1 wires gameplay by name: an actor's ``Event`` is the ``Tag`` of whatever
    it activates, so one trigger can drive several movers and a pair of doors
    can share a tag and open together. Only the link is recovered here — the
    behaviour behind it is the game's business.
    """
    tags = {}
    for actor in level.actors:
        tag = actor.text("Tag")
        if tag:
            tags.setdefault(tag, []).append(actor.name)

    out = []
    for actor in level.actors:
        if actor.cls not in TRIGGER_CLASSES and "trigger" not in actor.cls.lower():
            continue
        event = actor.text("Event")
        if not event and actor.cls in ("Teleporter",):
            continue                       # teleporters are emitted separately
        trigger_type = int(actor.num("TriggerType", 0))
        out.append({
            "name": actor.name,
            "class": actor.cls,
            "pos": _round3(space.point(actor.vec("Location"))),
            "event": event,
            # "event" is a C# keyword, so Unity's JsonUtility cannot bind it.
            "event_": event,
            "tag": actor.text("Tag"),
            "targets": sorted(tags.get(event, [])) if event else [],
            "trigger_type": TRIGGER_TYPE.get(trigger_type, str(trigger_type)),
            "radius": round(space.length(actor.num("CollisionRadius", 0)), 3),
            "height": round(space.length(actor.num("CollisionHeight", 0)), 3),
            "once": actor.text("bTriggerOnceOnly").lower() == "true",
            "delay": actor.num("ReTriggerDelay", 0),
            "message": actor.text("Message"),
            "initial_state": actor.text("InitialState"),
        })
    return out


def build_movers(level: Level, space: convert.Space) -> list:
    """Describe every mover: where it rests, and the keys it travels between.

    A Mover is a Brush subclass with its own brushwork, so its geometry is not
    part of the level mesh and has to travel separately. ``KeyPos``/``KeyRot``
    are *offsets* from the actor's location, and key 0 is the closed position —
    it is usually absent from the file because it equals the default of zero.
    """
    movers = []
    for actor in level.actors:
        if not is_mover(actor) or not actor.polygons:
            continue
        keys = []
        for index in range(8):                      # UE1 allows up to 8 keys
            if index == 0:
                raw_pos = actor.props.get("KeyPos")
                raw_rot = actor.props.get("KeyRot")
            else:
                raw_pos = actor.indexed.get("KeyPos", {}).get(index)
                raw_rot = actor.indexed.get("KeyRot", {}).get(index)
            if raw_pos is None and raw_rot is None and index:
                continue
            offset = _parse_vector(raw_pos)
            pitch, yaw, roll = _parse_rotator(raw_rot)
            keys.append({
                "position": _round3(space.point(offset)),
                "yaw": round(convert.yaw_to_unity_deg(yaw), 2),
                "pitch": round((pitch / convert.ROT_FULL) * 360.0, 2),
                "roll": round((roll / convert.ROT_FULL) * 360.0, 2),
            })
        if len(keys) < 2:
            continue                                # nothing to animate
        movers.append({
            "name": actor.name,
            "class": actor.cls,
            "tag": actor.text("Tag"),
            "position": _round3(space.point(actor.vec("Location"))),
            "keys": keys,
            "move_time": actor.num("MoveTime", 1.0),
            "stay_open_time": actor.num("StayOpenTime", 4.0),
            "initial_state": actor.text("InitialState") or "BumpOpenTimed",
            "trigger_once": actor.text("bTriggerOnceOnly").lower() == "true",
            "glide": actor.text("MoverGlideType"),
            "encroach": actor.text("MoverEncroachType"),
        })
    return movers


def _parse_vector(raw):
    if not raw:
        return (0.0, 0.0, 0.0)
    found = {a.upper(): float(v) for a, v in
             re.findall(r"([XYZ])=(-?[0-9.eE+]+)", raw, re.IGNORECASE)}
    return (found.get("X", 0.0), found.get("Y", 0.0), found.get("Z", 0.0))


def _parse_rotator(raw):
    out = {"PITCH": 0.0, "YAW": 0.0, "ROLL": 0.0}
    if raw:
        for k, v in re.findall(r"(Yaw|Pitch|Roll)=(-?[0-9.eE+]+)", raw, re.IGNORECASE):
            out[k.upper()] = float(v)
    return (out["PITCH"], out["YAW"], out["ROLL"])


def build_scene(level: Level, space: convert.Space, source: str, version: str) -> dict:
    lights = []
    for a in level.actors:
        if "light" not in a.cls.lower() and "LightBrightness" not in a.props:
            continue
        b = a.num("LightBrightness", 64)
        hue = a.num("LightHue", 0)
        sat = a.num("LightSaturation", 128)
        radius = a.num("LightRadius", 64)
        _, yaw, pitch = 0, a.rotator()[1], a.rotator()[0]
        light_type = int(a.num("LightType", LT_STEADY))
        effect = int(a.num("LightEffect", LE_NONE))
        entry = {
            "pos": _round3(space.point(a.vec("Location"))),
            "color": convert.unreal_light_to_rgb(hue, sat, b),
            "intensity": round(max(0.05, b / 255.0) * 3.0, 3),
            # LightRadius is approximate; treated as UU and converted. Tunable
            # in Unity — the raw value is preserved below.
            "range": round(space.length(radius) or 1.0, 3),
            "class": a.cls,
            "kind": LIGHT_KIND.get(light_type, "point"),
            "light_type": light_type,
            "effect": LIGHT_EFFECT.get(effect, ""),
            "period": a.num("LightPeriod", 0),
            "phase": a.num("LightPhase", 0),
            "raw": {"brightness": b, "hue": hue, "saturation": sat, "radius": radius,
                    "light_type": light_type, "light_effect": effect},
        }
        if entry["kind"] == "spot":
            entry["yaw"] = round(convert.yaw_to_unity_deg(yaw), 2)
            entry["pitch"] = round((pitch / convert.ROT_FULL) * 360.0, 2)
            entry["cone"] = a.num("LightCone", 128)
        lights.append(entry)

    starts = []
    for a in level.by_class("PlayerStart"):
        _, yaw, _ = a.rotator()
        starts.append({
            "pos": _round3(space.point(a.vec("Location"))),
            "yaw": round(convert.yaw_to_unity_deg(yaw), 2),
        })

    teleporters = []
    for a in level.by_class("Teleporter", "VisibleTeleporter"):
        teleporters.append({
            "pos": _round3(space.point(a.vec("Location"))),
            "tag": a.text("Tag"),
            "url": a.text("URL"),
        })

    pickups = []
    for a in level.actors:
        if _is_pickup(a.cls):
            pickups.append({
                "class": a.cls,
                "pos": _round3(space.point(a.vec("Location"))),
            })

    return {
        "meta": {
            "title": level.title,
            "author": level.author,
            "source": source,
            "converter": f"unreal2unity {version}",
            "uu_per_metre": space.uu_per_metre,
            "up_axis": "Y",
            "counts": {
                "lights": len(lights),
                "player_starts": len(starts),
                "teleporters": len(teleporters),
                "pickups": len(pickups),
                "brushes": len(level.by_class("Brush")),
            },
        },
        "lights": lights,
        "player_starts": starts,
        "teleporters": teleporters,
        "pickups": pickups,
        "geometry": "geometry.obj",
    }


def brush_world_polygons(actor: Actor):
    """Yield ``(polygon, world_space_vertices)`` for one brush, in Unreal units.

    Local -> less PrePivot -> MainScale -> rotate -> PostScale -> translate,
    matching UnrealEd's CSG. Shared by the mesh builder and by the sky
    classifier so both see exactly the same geometry. Vertices keep the brush's
    own order; see :func:`faces_reversed` for which way that faces.
    """
    loc = actor.vec("Location")
    pivot = actor.vec("PrePivot")
    rot = actor.rotator()
    mat = convert.rotator_matrix(*rot) if any(rot) else None
    mscale = _scale_of(actor, "MainScale")
    pscale = _scale_of(actor, "PostScale")
    for poly in actor.polygons:
        world = []
        for v in poly.verts:
            v = (v[0] - pivot[0], v[1] - pivot[1], v[2] - pivot[2])
            p = (v[0] * mscale[0], v[1] * mscale[1], v[2] * mscale[2])
            if mat is not None:
                p = convert.apply_matrix(mat, p)
            p = (p[0] * pscale[0], p[1] * pscale[1], p[2] * pscale[2])
            world.append((p[0] + loc[0], p[1] + loc[1], p[2] + loc[2]))
        yield poly, world


def faces_reversed(actor: Actor) -> bool:
    """Whether a placed brush's vertex order faces away from where UT draws it.

    A brush's own polygons wind with their right-handed normal pointing out of
    the brush. UT draws an added brush from outside but a subtracted one — the
    room you stand in — from inside, and a negative scale reverses the order
    again. Most UT brushes carry ``MainScale`` Z=-1, so that case is the norm.
    """
    mscale = _scale_of(actor, "MainScale")
    pscale = _scale_of(actor, "PostScale")
    mirrored = (mscale[0] * mscale[1] * mscale[2]
                * pscale[0] * pscale[1] * pscale[2]) < 0
    subtractive = actor.props.get("CsgOper", "").strip().lower() in _CSG_SUBTRACT
    return mirrored != subtractive


def brush_world_bounds(level: Level) -> dict:
    """Map ``id(brush actor)`` -> world-space bounding box, for sky detection."""
    from . import sky as sky_mod
    out = {}
    for actor in level.by_class("Brush"):
        points = [v for _, world in brush_world_polygons(actor) for v in world]
        box = sky_mod.brush_bounds(actor, points)
        if box is not None:
            out[id(actor)] = box
    return out


def build_obj(level: Level, space: convert.Space, textures=None,
              mtl_name: str = "", only=None, exclude=None,
              drop_flags: int = 0, offset=(0.0, 0.0, 0.0),
              name: str = "UnrealLevel") -> str:
    """Weld every brush's polygons into one OBJ mesh in Unity coordinates.

    When ``textures`` is supplied (``{name: Texture}``), the mesh also carries
    UVs and is split into ``usemtl`` groups — one per Unreal texture — so the
    material library from :func:`build_mtl` binds correctly.

    ``only``/``exclude`` are sets of ``id(actor)`` used to split the playable
    mesh from the skybox. ``drop_flags`` skips polygons carrying any of those
    Unreal PolyFlags. ``offset`` is subtracted (in Unreal units, before the
    axis swap) so a sky room can be re-centred on its ``SkyZoneInfo``.
    """
    out = ["# Generated by unreal2unity — CSG brushwork -> Unity mesh",
           "# Coordinates: metres, Y-up, X negated for Unity's OBJ importer"]
    if mtl_name:
        out.append(f"mtllib {mtl_name}")
    out.append(f"o {name}")
    vlines, nlines, tlines = [], [], []
    vcount = 0
    ncount = 0
    tcount = 0
    # Faces are grouped by material so the OBJ carries one usemtl run each,
    # rather than interleaving materials face by face.
    faces_by_material: dict = {}

    for a in level.actors:
        # Any actor carrying brushwork, not just class "Brush" — Movers are
        # subclasses with their own geometry. The CSG booleans are not
        # re-evaluated, so every polygon not filtered out below is baked as
        # visible; only which way it faces follows the brush's operation.
        if not a.polygons or is_builder_brush(a):
            continue
        if only is not None:
            if id(a) not in only:
                continue
        else:
            # Movers travel independently, so they are never part of the level
            # mesh unless asked for by id.
            if is_mover(a):
                continue
            if exclude is not None and id(a) in exclude:
                continue

        reverse = faces_reversed(a)
        for poly, world in brush_world_polygons(a):
            if drop_flags and (poly.flags & drop_flags):
                continue
            world_uu = [obj_xyz(space.point((p[0] - offset[0], p[1] - offset[1],
                                             p[2] - offset[2]))) for p in world]

            # From the placed polygon, not poly.normal: that is brush-local, so
            # blind to rotation, mirroring and subtraction.
            n = _newell(world)
            length = sum(c * c for c in n) ** 0.5 or 1.0
            if reverse:
                length = -length
            n = obj_xyz(space.direction([c / length for c in n]))
            nlines.append(f"vn {n[0]:.5f} {n[1]:.5f} {n[2]:.5f}")
            ncount += 1

            base = vcount + 1
            for w in world_uu:
                vlines.append(f"v {w[0]:.5f} {w[1]:.5f} {w[2]:.5f}")
            vcount += len(world_uu)

            uv_base = 0
            if textures is not None:
                tex = textures.get(poly.texture)
                w_px = tex.width if tex is not None else 256
                h_px = tex.height if tex is not None else 256
                uv_base = tcount + 1
                for u, v in polygon_uvs(poly, w_px, h_px):
                    tlines.append(f"vt {u:.6f} {v:.6f}")
                tcount += len(poly.verts)

            # Two-sided faces get a second, reversed copy with its own normal.
            # Doing it in the mesh rather than by disabling backface culling
            # keeps it working on any shader and render pipeline — the built-in
            # Standard shader exposes no cull mode at all.
            two_sided = bool(poly.flags & _PF_TWO_SIDED)
            if two_sided:
                nlines.append(f"vn {-n[0]:.5f} {-n[1]:.5f} {-n[2]:.5f}")
                ncount += 1
                back_normal = ncount

            # Fan triangulate, reversing once for the X that obj_xyz mirrors and
            # once more if the brush's own order faces the wrong way. Unity's
            # importer mirrors X back and keeps the side that faced the viewer.
            ring = list(range(len(world_uu)))
            if not reverse:
                ring.reverse()
            bucket = faces_by_material.setdefault(material_name(poly.texture), [])
            front_normal = ncount - 1 if two_sided else ncount
            for i in range(1, len(ring) - 1):
                corners = (ring[0], ring[i], ring[i + 1])
                if textures is not None:
                    bucket.append("f " + " ".join(
                        f"{base + c}/{uv_base + c}/{front_normal}" for c in corners))
                    if two_sided:
                        bucket.append("f " + " ".join(
                            f"{base + c}/{uv_base + c}/{back_normal}"
                            for c in reversed(corners)))
                else:
                    bucket.append("f " + " ".join(
                        f"{base + c}//{front_normal}" for c in corners))
                    if two_sided:
                        bucket.append("f " + " ".join(
                            f"{base + c}//{back_normal}" for c in reversed(corners)))

    out.extend(vlines)
    out.extend(tlines)
    out.extend(nlines)
    for material in sorted(faces_by_material):
        if textures is not None:
            out.append(f"usemtl {material}")
        out.extend(faces_by_material[material])
    out.append("")
    return "\n".join(out)


def _round3(p):
    return [round(c, 3) for c in p]
