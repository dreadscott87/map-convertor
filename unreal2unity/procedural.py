"""Recover Unreal Engine 1's procedural textures — fire, water, ice, waves.

UE1 generates these every frame rather than storing pixels, so their mip data
is present but empty and a straight read yields nothing. There are two distinct
cases, and they need opposite treatment:

* ``WetTexture`` and ``IceTexture`` **animate a real bitmap**. They name it in
  ``SourceTexture`` (usually an import into another ``.utx``), so the honest
  answer is to follow that reference and use the actual pixels. Across a full
  UT99 install that resolves for 99 of 99 such textures.

* ``FireTexture`` and ``WaveTexture`` have no source at all. UE1 runs a
  spark-and-heat cellular automaton and maps the heat through the object's
  palette — which is exactly a heat ramp, e.g. ``(0,0,0) -> (163,31,0) ->
  (255,167,0) -> (255,211,127) -> (255,255,255)``. Every parameter that drives
  it is stored (``SparkType``, ``RenderHeat``, ``FX_Heat``, ``FX_Size``,
  ``FX_Area``, ``FX_HorizSpeed``, ``FX_VertSpeed``, ``NumSparks``, ``bRising``),
  so the simulation is re-runnable here.

The simulated results are **approximations, not extractions**: UE1 seeds its
sparks at runtime and the positions are not saved, so the output looks like the
original rather than matching it pixel for pixel. Anything simulated is flagged
``approximate`` in ``scene.json`` so it can never be mistaken for real data.

Randomness is seeded from the texture's name, so a given map always converts to
the same pixels.
"""

from __future__ import annotations

import random

# Classes whose pixels are generated rather than stored.
SOURCE_BACKED = ("WetTexture", "IceTexture")      # animate another texture
SIMULATED = ("FireTexture", "WaveTexture")        # generated from a palette
# Canvases that UnrealScript draws into at runtime — security monitors,
# scrolling message boards. They hold no pixels and no parameters, so there is
# nothing to extract or simulate; a placeholder keeps the surface textured and
# flags it as something to hook up to a RenderTexture.
SCRIPTED = ("ScriptedTexture",)
PROCEDURAL = SOURCE_BACKED + SIMULATED + SCRIPTED


def is_procedural(class_name: str) -> bool:
    return class_name in PROCEDURAL


def _number(props, key, default=0):
    entries = props.get(key)
    if not entries:
        return default
    value = entries[0][0]
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _flag(props, key, default=False):
    entries = props.get(key)
    return bool(entries[0][0]) if entries else default


def source_reference(props):
    """The object reference a water/ice texture animates, or ``None``."""
    entries = props.get("SourceTexture")
    if not entries:
        return None
    try:
        return int(entries[0][0])
    except (TypeError, ValueError):
        return None


def _apply_palette(heat, palette, width, height, masked=False):
    """Map an 8-bit heat buffer through a palette into RGBA bytes."""
    rgba = bytearray(width * height * 4)
    size = len(palette)
    for i, value in enumerate(heat):
        r, g, b, _ = palette[value if value < size else size - 1]
        o = i * 4
        rgba[o] = r
        rgba[o + 1] = g
        rgba[o + 2] = b
        rgba[o + 3] = 0 if (masked and value == 0) else 255
    return bytes(rgba)


def render_fire(props, palette, width, height, frames=1, warmup=48, name=""):
    """Simulate ``FireTexture`` and return a list of RGBA frames.

    UE1's fire is a heat buffer: sparks inject heat, then each cell averages its
    neighbours one row towards the source and loses a little, which is what
    makes flame shapes rise and fade. ``RenderHeat`` controls how slowly heat
    decays, so it effectively sets flame height.
    """
    rng = random.Random(f"fire:{name}:{width}x{height}")
    heat = bytearray(width * height)

    spark_heat = max(1, min(255, int(_number(props, "FX_Heat", 255))))
    render_heat = _number(props, "RenderHeat", 200)
    rising = _flag(props, "bRising", True)
    # Higher RenderHeat means heat lingers, so flames reach further.
    decay = max(1, int((272 - render_heat) / 24))
    # FX_Size sets how wide each spark burns.
    blob = max(0, min(width // 8, int(_number(props, "FX_Size", 32) / 32)))
    # Sparse seeds, not a saturated row: flame tongues only form where the
    # source is broken up. Seeding every cell yields a flat vertical gradient.
    spark_count = max(3, min(width // 4, int(_number(props, "NumSparks", 32) / 6) + 3))

    # Sparks sit on the row heat flows away from, spread over the full width so
    # the texture still tiles seamlessly.
    seed_row = height - 1 if rising else 0
    sparks = [rng.randrange(width) for _ in range(spark_count)]

    def step():
        base_row = seed_row * width
        # The source cools too, so gaps between tongues stay dark.
        for x in range(width):
            value = heat[base_row + x] - decay * 3
            heat[base_row + x] = value if value > 0 else 0
        # Re-seed, drifting each spark so successive frames differ.
        for i, x in enumerate(sparks):
            x = (x + rng.randint(-2, 2)) % width
            sparks[i] = x
            if rng.random() > 0.85:          # brief gaps make it flicker
                continue
            value = int(spark_heat * rng.uniform(0.6, 1.0))
            for dx in range(-blob, blob + 1):
                index = base_row + ((x + dx) % width)
                if heat[index] < value:
                    heat[index] = value
        # Diffuse towards the far edge.
        rows = range(height - 2, -1, -1) if rising else range(1, height)
        source = 1 if rising else -1
        for y in rows:
            row = y * width
            near = (y + source) * width
            far = (y + 2 * source) * width
            far_ok = 0 <= far < width * height
            for x in range(width):
                left = (x - 1) % width
                right = (x + 1) % width
                total = heat[near + left] + heat[near + x] + heat[near + right]
                total += heat[far + x] if far_ok else heat[near + x]
                value = (total >> 2) - decay
                heat[row + x] = value if value > 0 else 0

    for _ in range(warmup):
        step()

    out = []
    for _ in range(max(1, frames)):
        step()
        out.append(_apply_palette(heat, palette, width, height))
    return out


def render_wave(props, palette, width, height, frames=1, name=""):
    """Simulate ``WaveTexture`` — interfering ripples, palette-mapped."""
    import math

    rng = random.Random(f"wave:{name}:{width}x{height}")
    drops = max(2, min(12, int(_number(props, "NumDrops", 6) or 6)))
    centres = [(rng.randrange(width), rng.randrange(height)) for _ in range(drops)]
    frequency = max(1.0, _number(props, "FX_Frequency", 8) or 8) / 2.0
    amplitude = _number(props, "FX_Amplitude", 255) or 255

    out = []
    span = len(palette) - 1
    for frame in range(max(1, frames)):
        phase = (frame / max(1, frames)) * 2.0 * math.pi
        heat = bytearray(width * height)
        for y in range(height):
            for x in range(width):
                total = 0.0
                for cx, cy in centres:
                    # Wrap distances so the texture still tiles.
                    dx = min(abs(x - cx), width - abs(x - cx))
                    dy = min(abs(y - cy), height - abs(y - cy))
                    d = math.sqrt(dx * dx + dy * dy)
                    total += math.cos(d / frequency - phase) / (1.0 + d * 0.08)
                value = 0.5 + 0.5 * total / len(centres)
                value = value * (amplitude / 255.0)
                heat[y * width + x] = max(0, min(span, int(value * span)))
        out.append(_apply_palette(heat, palette, width, height))
    return out


def render_placeholder(width, height, palette=None):
    """A flat fill for a runtime-drawn canvas, dark enough to read as a screen."""
    if palette and len(palette) > 8:
        r, g, b, _ = palette[len(palette) // 8]
    else:
        r, g, b = 24, 26, 32
    return bytes(bytearray((r, g, b, 255)) * (width * height))


def render(class_name, props, palette, width, height, frames=1, name=""):
    """Simulate a procedural texture, or return ``[]`` if it is source-backed."""
    if width <= 0 or height <= 0:
        return []
    if class_name in SCRIPTED:
        return [render_placeholder(width, height, palette)]
    if not palette:
        return []
    if class_name == "FireTexture":
        return render_fire(props, palette, width, height, frames=frames, name=name)
    if class_name == "WaveTexture":
        return render_wave(props, palette, width, height, frames=frames, name=name)
    return []
