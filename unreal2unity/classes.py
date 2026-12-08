"""Read class default properties out of ``.u`` script packages.

A map places an *actor*, not a mesh. Across all 84 shipped UT99 maps, exactly
one actor of 80567 serialises a ``Mesh`` property — every decoration leaves it
at the class default, so the map never says what to draw. Recovering torches,
flares and fans therefore means reading the defaults of classes like
``TorchFlame`` out of ``UnrealShare.u``.

UE1 stores a class's defaults as an ordinary tagged property list at the end of
the ``Class`` object, after a variable amount of script metadata (bytecode,
dependencies, GUID). Rather than decode all of that, the block is located by
the property that everything else here relies on: a tagged property list must
terminate exactly at the end of the object. Several offsets can satisfy that by
chance, so a candidate is only accepted when the ``Mesh`` it yields actually
resolves to a mesh object in the package — the answer has to be corroborated,
not merely parseable.
"""

from __future__ import annotations

import struct

from . import unr

# Defaults worth recovering. Mesh is the point; the rest describe how the
# actor is drawn and are cheap to carry along.
DEFAULT_KEYS = ("Mesh", "Skin", "Texture", "DrawScale", "DrawType",
                "bHidden", "AmbientGlow", "ScaleGlow", "Sprite")


def _read_property_list(pkg, start, end):
    """Parse a tagged property list, or raise if it does not fit exactly."""
    r = unr._Reader(pkg.data, start)
    props = {}
    while r.p < end:
        name_index = r.index()
        if not (0 <= name_index < len(pkg.names)):
            raise ValueError("bad name index")
        name = pkg.name(name_index)
        if name == "None":
            break
        info = r.u8()
        ptype = info & 0x0F
        size_desc = (info >> 4) & 0x07
        if ptype == unr.PT_STRUCT:
            r.index()
        if size_desc < 5:
            size = (1, 2, 4, 12, 16)[size_desc]
        elif size_desc == 5:
            size = r.u8()
        elif size_desc == 6:
            size = r.u16()
        else:
            size = r.u32()
        if (info & 0x80) and ptype != unr.PT_BOOL:
            b = r.u8()
            if (b & 0x80) and (b & 0xC0) == 0x80:
                r.u8()
            elif b & 0x80:
                r.p += 3
        value_at = r.p
        if ptype in (unr.PT_OBJECT, unr.PT_CLASS):
            value = pkg.object_name(r.index())
        elif ptype == unr.PT_BYTE:
            value = r.u8()
        elif ptype == unr.PT_INT:
            value = r.i32()
        elif ptype == unr.PT_FLOAT:
            value = r.f32()
        elif ptype == unr.PT_NAME:
            value = pkg.name(r.index())
        elif ptype == unr.PT_BOOL:
            value = bool(info & 0x80)
        else:
            value = None
        if ptype != unr.PT_BOOL:
            r.p = value_at + size
        props.setdefault(name, value)
    if r.p != end:
        raise ValueError("property list does not end with the object")
    return props


def class_defaults(pkg, export, corroborate=None) -> dict:
    """Default properties of one ``Class`` export.

    ``corroborate`` is called with a candidate's parsed properties and should
    return True when they look real. Without it the earliest offset that parses
    is taken, which is frequently a false positive: starting mid-structure can
    still yield a well-formed list of genuine names.
    """
    start, end = export["offset"], export["offset"] + export["size"]
    fallback = None
    for offset in range(start, end):
        try:
            props = _read_property_list(pkg, offset, end)
        except (ValueError, IndexError, struct.error, OverflowError):
            continue
        if not props:
            continue
        if corroborate is None or corroborate(props):
            return props
        if fallback is None:
            fallback = props
    return fallback or {}


def find_actor_meshes(packages, wanted_classes) -> dict:
    """Map actor class name -> its default ``Mesh`` name and draw settings.

    ``packages`` are open ``.u`` packages. A class is only reported when its
    default mesh resolves to a mesh object that actually exists, which is what
    separates a real read from a lucky one.
    """
    from . import mesh as mesh_module

    # Maps and packages disagree on case — a map places "lightbox" while
    # Botpack.u defines "LightBox" — so match loosely and keep the map's
    # spelling, which is what the actors are keyed on.
    wanted_lookup = ({c.lower(): c for c in wanted_classes}
                     if wanted_classes else None)
    out = {}
    for pkg in packages:
        available = {pkg.name(e["name"]).lower()
                     for e in pkg.exports
                     if pkg.class_name(e) in mesh_module.MESH_CLASSES}
        if not available:
            continue

        def corroborate(props):
            name = props.get("Mesh")
            return bool(name) and str(name).lower() in available

        for export in pkg.exports:
            if pkg.class_name(export) != "Class":
                continue
            name = pkg.name(export["name"])
            if wanted_lookup is not None:
                asked = wanted_lookup.get(name.lower())
                if asked is None:
                    continue
                name = asked
            if name in out:
                continue
            props = class_defaults(pkg, export, corroborate)
            mesh_name = props.get("Mesh")
            if not mesh_name or str(mesh_name).lower() not in available:
                continue
            out[name] = {
                "mesh": str(mesh_name),
                "package": getattr(pkg, "_source_name", ""),
                "skin": str(props.get("Skin") or props.get("Texture") or ""),
                "draw_scale": props.get("DrawScale") or 1.0,
            }
    return out
