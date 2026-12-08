"""Parser for Unreal Engine 1/2 ``.t3d`` text map exports.

A ``.t3d`` file is what UnrealEd writes when you *Export* a level as text.
It is a nested, line-oriented format::

    Begin Map
      Begin Actor Class=Light Name=Light0
         Location=(X=1596.6,Y=1371.4,Z=1006.1)
         LightBrightness=225
      End Actor
      Begin Actor Class=Brush Name=Brush3
         Location=(X=6480.0,Y=464.0,Z=224.0)
         Begin Brush Name=Brush
           Begin PolyList
             Begin Polygon Texture=Foo Flags=0
               Origin   -75.0,-75.0,-12.5
               Normal   -1.0,0.0,0.0
               Vertex   -75.0,-75.0,-12.5
               ...
             End Polygon
           End PolyList
         End Brush
      End Actor
    End Map

This module turns that into plain Python objects. It is deliberately
dependency-free (stdlib only) and tolerant of the small dialect differences
between Unreal 1 (UT99), Unreal 2 (UT2004) and later text exports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# A property line inside an actor:  ``   Key=Value``  or  ``   Key(3)=Value``.
_PROP_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)(?:\((\d+)\))?=(.*)$")

# ``X=..,Y=..,Z=..`` inside a parenthesised value (order-independent, any subset).
_AXIS_RE = re.compile(r"([XYZ])=(-?[0-9.eE+]+)", re.IGNORECASE)

# A bare comma-separated triple:  ``-00075.000000,+00075.000000,-00012.500000``.
_TRIPLE_RE = re.compile(
    r"(-?[0-9.eE+]+)\s*,\s*(-?[0-9.eE+]+)\s*,\s*(-?[0-9.eE+]+)"
)

Vec3 = tuple  # (float, float, float)


class MapFormatError(Exception):
    """Raised when a file cannot be read as a map in any supported format.

    Lives here because this module defines the shared ``Level``/``Actor``/
    ``Polygon`` model that every reader targets; :class:`unreal2unity.unr.
    UnrealPackageError` subclasses it, so callers can catch this one type.
    """


@dataclass
class Polygon:
    """One face of a brush, in brush-local coordinates.

    ``tex_u``/``tex_v`` are Unreal's texture axes: vectors in brush space whose
    dot product with a vertex (relative to ``origin``) gives that vertex's
    position along the texture in *texels*. Together with ``pan_u``/``pan_v``
    and the texture's pixel size they yield UVs — see
    :func:`unreal2unity.emit.polygon_uvs`.

    ``texture_package`` is the root Unreal package a texture came from
    (e.g. ``UTtech1``); it is what tells the extractor which ``.utx`` to open.
    Only the ``.unr`` reader can know it — ``.t3d`` exports record just the name.
    """

    texture: str = ""
    origin: Vec3 = (0.0, 0.0, 0.0)
    normal: Vec3 = (0.0, 0.0, 0.0)
    verts: list = field(default_factory=list)  # list[Vec3], a fan-orderable ring
    tex_u: Vec3 = (0.0, 0.0, 0.0)
    tex_v: Vec3 = (0.0, 0.0, 0.0)
    pan_u: int = 0
    pan_v: int = 0
    texture_package: str = ""
    flags: int = 0          # Unreal PolyFlags; see unreal2unity.sky.PF_*


@dataclass
class Actor:
    """A single ``Begin Actor ... End Actor`` block."""

    cls: str
    name: str
    props: dict = field(default_factory=dict)  # key -> raw RHS string
    indexed: dict = field(default_factory=dict)  # key -> {index: raw RHS}
    polygons: list = field(default_factory=list)  # list[Polygon] (brushes only)

    # ---- typed accessors -------------------------------------------------
    def vec(self, key: str, default: Vec3 = (0.0, 0.0, 0.0)) -> Vec3:
        """Read a ``(X=..,Y=..,Z=..)`` property as an (x, y, z) float tuple."""
        raw = self.props.get(key)
        if raw is None:
            return default
        found = {a.upper(): float(v) for a, v in _AXIS_RE.findall(raw)}
        return (found.get("X", 0.0), found.get("Y", 0.0), found.get("Z", 0.0))

    def rotator(self, key: str = "Rotation") -> tuple:
        """Read a ``(Yaw=..,Pitch=..,Roll=..)`` rotator as raw Unreal units."""
        raw = self.props.get(key, "")
        out = {"YAW": 0.0, "PITCH": 0.0, "ROLL": 0.0}
        for k, v in re.findall(r"(Yaw|Pitch|Roll)=(-?[0-9.eE+]+)", raw, re.IGNORECASE):
            out[k.upper()] = float(v)
        return (out["PITCH"], out["YAW"], out["ROLL"])

    def num(self, key: str, default: float = 0.0) -> float:
        raw = self.props.get(key)
        if raw is None:
            return default
        try:
            return float(raw)
        except ValueError:
            return default

    def text(self, key: str, default: str = "") -> str:
        raw = self.props.get(key, default)
        return raw.strip().strip('"') if isinstance(raw, str) else default


@dataclass
class Level:
    title: str = ""
    author: str = ""
    actors: list = field(default_factory=list)  # list[Actor]

    def by_class(self, *classes: str) -> list:
        want = {c.lower() for c in classes}
        return [a for a in self.actors if a.cls.lower() in want]


def _triple(line: str) -> Vec3:
    m = _TRIPLE_RE.search(line)
    if not m:
        return (0.0, 0.0, 0.0)
    return (float(m.group(1)), float(m.group(2)), float(m.group(3)))


def parse(text: str) -> Level:
    """Parse ``.t3d`` source text into a :class:`Level`."""
    level = Level()
    actor: Actor | None = None
    poly: Polygon | None = None
    # Depth of nested Begin/End blocks *below* the current actor (Brush,
    # PolyList, Polygon...). We only capture actor props at the top actor level
    # so that nested brush metadata never masquerades as an actor property.
    in_polylist = False

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()

        # ---- structural tokens ------------------------------------------
        if low.startswith("begin actor"):
            cls = _kv(stripped, "Class") or "Actor"
            name = _kv(stripped, "Name") or cls
            actor = Actor(cls=cls, name=name)
            continue
        if low.startswith("end actor"):
            if actor is not None:
                level.actors.append(actor)
                _maybe_level_info(level, actor)
            actor = None
            in_polylist = False
            continue
        if actor is None:
            continue

        if low.startswith("begin polylist"):
            in_polylist = True
            continue
        if low.startswith("end polylist"):
            in_polylist = False
            continue
        if low.startswith("begin polygon"):
            poly = Polygon(texture=_kv(stripped, "Texture") or "")
            raw_flags = _kv(stripped, "Flags")
            if raw_flags:
                try:
                    # .t3d prints PolyFlags as a *signed* 32-bit int, so the
                    # editor-only high bits come back negative; PolyFlags is
                    # unsigned, hence the mask.
                    poly.flags = int(raw_flags) & 0xFFFFFFFF
                except ValueError:
                    pass
            continue
        if low.startswith("end polygon"):
            if poly is not None and len(poly.verts) >= 3:
                actor.polygons.append(poly)
            poly = None
            continue

        # ---- polygon body -----------------------------------------------
        if poly is not None:
            if low.startswith("origin"):
                poly.origin = _triple(stripped)
            elif low.startswith("normal"):
                poly.normal = _triple(stripped)
            elif low.startswith("vertex"):
                poly.verts.append(_triple(stripped))
            elif low.startswith("textureu"):
                poly.tex_u = _triple(stripped)
            elif low.startswith("texturev"):
                poly.tex_v = _triple(stripped)
            elif low.startswith("pan"):
                pan = dict(
                    (k.upper(), int(float(v)))
                    for k, v in re.findall(r"\b([UV])\s*=\s*(-?[0-9.eE+]+)", stripped)
                )
                poly.pan_u = pan.get("U", 0)
                poly.pan_v = pan.get("V", 0)
            elif low.startswith("texture") and not low.startswith(("textureu", "texturev")):
                # Some dialects put ``Texture=Name`` on its own line. Guard against
                # the ``TextureU``/``TextureV`` axis lines, which share the prefix
                # but carry a coordinate triple rather than a name.
                poly.texture = poly.texture or (_kv(stripped, "Texture") or stripped.split("=", 1)[-1].strip())
            continue

        # Ignore other nested brush lines (Settings, scale, etc.).
        if in_polylist or low.startswith("begin ") or low.startswith("end "):
            continue

        # ---- actor property ---------------------------------------------
        m = _PROP_RE.match(line)
        if not m:
            continue
        key, idx, value = m.group(1), m.group(2), m.group(3).strip()
        if idx is None:
            actor.props[key] = value
        else:
            actor.indexed.setdefault(key, {})[int(idx)] = value

    return level


def _kv(token_line: str, key: str) -> str | None:
    """Pull ``Key=Value`` (unquoted, up to whitespace) from a Begin line."""
    m = re.search(rf"\b{re.escape(key)}=(\"[^\"]*\"|\S+)", token_line, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).strip().strip('"')


def _maybe_level_info(level: Level, actor: Actor) -> None:
    if actor.cls.lower() == "levelinfo":
        level.title = actor.text("Title", level.title)
        level.author = actor.text("Author", level.author)


def parse_file(path) -> Level:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse(fh.read())
