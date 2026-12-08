"""Tests for UE1's procedural textures — fire, water, ice, waves, canvases.

These textures store no pixels, so they need three different answers depending
on the class, and the tests below pin which answer each one gets.

Run with: ``python -m pytest`` (or ``python tests/test_procedural.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import procedural, texture  # noqa: E402

# A heat ramp shaped like a real fire palette: black through red and orange to
# white, which is what makes the simulation's output read as flame.
FIRE_PALETTE = [(min(255, i * 2), max(0, min(255, i * 2 - 120)),
                 max(0, min(255, i * 2 - 200)), 255) for i in range(256)]


def _props(**kwargs):
    """Properties in the shape Package.properties() returns."""
    return {k: [(v, 0)] for k, v in kwargs.items()}


def test_classification():
    assert procedural.is_procedural("FireTexture")
    assert procedural.is_procedural("WetTexture")
    assert procedural.is_procedural("ScriptedTexture")
    assert not procedural.is_procedural("Texture")
    assert "WetTexture" in procedural.SOURCE_BACKED
    assert "FireTexture" in procedural.SIMULATED


def test_source_reference_is_read_as_an_object_index():
    assert procedural.source_reference(_props(SourceTexture=-22)) == -22
    assert procedural.source_reference({}) is None


def test_fire_produces_flame_shaped_heat():
    """Hot at the source, cool far away, and varying across the width."""
    frames = procedural.render_fire(_props(RenderHeat=200, FX_Heat=255,
                                           NumSparks=64, bRising=True),
                                    FIRE_PALETTE, 64, 64, frames=1, name="t")
    rgba = frames[0]

    def brightness(row):
        return sum(rgba[(row * 64 + x) * 4] for x in range(64)) / 64

    assert brightness(63) > brightness(32) > brightness(2), "fire should fade upward"
    top = [rgba[(4 * 64 + x) * 4] for x in range(64)]
    assert max(top) - min(top) > 10, "flames should vary across the width, not be a flat ramp"


def test_fire_is_deterministic_for_a_given_name():
    """A map must convert to the same pixels every time."""
    args = (_props(RenderHeat=200, FX_Heat=255), FIRE_PALETTE, 32, 32)
    a = procedural.render_fire(*args, frames=2, name="torch")
    b = procedural.render_fire(*args, frames=2, name="torch")
    c = procedural.render_fire(*args, frames=2, name="other")
    assert a == b
    assert a != c, "different textures should not be identical"


def test_fire_frames_differ():
    frames = procedural.render_fire(_props(RenderHeat=200), FIRE_PALETTE,
                                    32, 32, frames=4, name="t")
    assert len(frames) == 4
    assert len(set(frames)) == 4, "an animation needs distinct frames"


def test_fire_tiles_horizontally():
    """Unreal surfaces tile, so a seam at the wrap would be visible."""
    rgba = procedural.render_fire(_props(RenderHeat=220), FIRE_PALETTE,
                                  64, 64, frames=1, name="t")[0]
    row = 40
    left = rgba[(row * 64 + 0) * 4]
    right = rgba[(row * 64 + 63) * 4]
    middle = [rgba[(row * 64 + x) * 4] for x in range(64)]
    spread = max(middle) - min(middle) or 1
    assert abs(left - right) <= spread, "wrap seam is sharper than normal variation"


def test_wave_is_bounded_and_animated():
    frames = procedural.render_wave(_props(NumDrops=5, FX_Frequency=8),
                                    FIRE_PALETTE, 32, 32, frames=3, name="w")
    assert len(frames) == 3
    assert len(set(frames)) == 3
    assert all(len(f) == 32 * 32 * 4 for f in frames)


def test_render_dispatches_by_class():
    assert procedural.render("FireTexture", _props(), FIRE_PALETTE, 16, 16, name="a")
    assert procedural.render("WaveTexture", _props(), FIRE_PALETTE, 16, 16, name="a")
    # Water and ice are not simulated — their pixels come from SourceTexture.
    assert procedural.render("WetTexture", _props(), FIRE_PALETTE, 16, 16) == []
    assert procedural.render("IceTexture", _props(), FIRE_PALETTE, 16, 16) == []


def test_scripted_texture_gets_a_placeholder_without_a_palette():
    """Runtime canvases have no palette to work from and must still produce one."""
    frames = procedural.render("ScriptedTexture", _props(), None, 8, 8)
    assert len(frames) == 1
    assert len(frames[0]) == 8 * 8 * 4
    assert frames[0][3] == 255, "placeholder must be opaque"


def test_texture_flags_and_animation_property():
    plain = texture.Texture("a", "P", 4, 4, b"\0" * 64)
    assert not plain.animated and not plain.approximate
    animated = texture.Texture("b", "P", 4, 4, b"\0" * 64,
                               frames=[b"\0" * 64, b"\1" * 64], approximate=True)
    assert animated.animated and animated.approximate
    assert "approximate" in repr(animated)


def test_animation_manifest_lists_only_animated_textures():
    textures = {
        "still": texture.Texture("still", "P", 4, 4, b"\0" * 64),
        "fire": texture.Texture("fire", "P", 4, 4, b"\0" * 64,
                                frames=[b"\0" * 64, b"\1" * 64, b"\2" * 64],
                                approximate=True, source_class="FireTexture"),
    }
    manifest = texture.animation_manifest(textures, fps=10)
    assert len(manifest) == 1
    entry = manifest[0]
    assert entry["name"] == "fire"
    assert entry["frames"] == ["fire.png", "fire_f1.png", "fire_f2.png"]
    assert entry["fps"] == 10
    assert entry["approximate"] is True


def test_export_writes_a_file_per_frame():
    import shutil, tempfile
    out = tempfile.mkdtemp()
    try:
        textures = {"fire": texture.Texture("fire", "P", 2, 2, b"\0" * 16,
                                            frames=[b"\0" * 16, b"\1" * 16])}
        texture.export_textures(textures, out)
        assert os.path.exists(os.path.join(out, "fire.png"))
        assert os.path.exists(os.path.join(out, "fire_f1.png"))
        assert not os.path.exists(os.path.join(out, "fire_f2.png"))
    finally:
        shutil.rmtree(out)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
