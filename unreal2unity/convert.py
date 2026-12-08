"""Coordinate, unit and colour conversion from Unreal to Unity conventions.

**Coordinate systems**

Unreal (UE1/UE2) is a left-handed, Z-up world:
    +X = forward, +Y = right, +Z = up.
Unity is a left-handed, Y-up world:
    +X = right, +Y = up, +Z = forward.

Mapping semantic axis to semantic axis (forward->forward, right->right,
up->up) and preserving handedness gives::

    unity.x = unreal.Y   (right  -> right)
    unity.y = unreal.Z   (up     -> up)
    unity.z = unreal.X   (forward-> forward)

then everything is scaled from Unreal Units (UU) to metres.

**Rotators**

Unreal stores rotations as 16-bit "unreal units": 65536 == 360 degrees.
Yaw is about Z (up), Pitch about Y, Roll about X.
"""

from __future__ import annotations

import colorsys
import math

# Default world scale, anchored on the player so converted maps are walkable
# at the same proportions the original game had.
#
# UT99's own figure: Botpack.TournamentPlayer has CollisionRadius=17 and
# CollisionHeight=39, i.e. a capsule 78 UU tall and 34 UU across. Matching that
# to a 1.8 m character gives 78 / 1.8 = 43.33 UU per metre.
#
# This was 52.5, which is the UT2003/UE2 figure and does not follow from the
# comment that accompanied it (78 UU / 1.75 m is 44.6, not 52.5). At 52.5 a
# UT99 map converts ~21% undersized: the 78 UU player-space becomes 1.49 m, so
# doorways, ledge gaps and jump distances all come out too tight, and every
# actor position inherits the same error.
#
# Configurable on the CLI (--uu-per-metre) for maps from later engines.
DEFAULT_UU_PER_METRE = 43.33

# Unreal rotator full circle.
ROT_FULL = 65536.0


class Space:
    """Holds the conversion parameters and applies them to points/vectors."""

    def __init__(self, uu_per_metre: float = DEFAULT_UU_PER_METRE):
        self.uu_per_metre = uu_per_metre
        self.s = 1.0 / uu_per_metre

    def point(self, p) -> list:
        """Unreal world point (UU) -> Unity world point (metres)."""
        x, y, z = p
        return [y * self.s, z * self.s, x * self.s]

    def direction(self, v) -> list:
        """Unreal direction -> Unity direction: the same axis swap, unscaled."""
        x, y, z = v
        return [y, z, x]

    def length(self, uu: float) -> float:
        """A scalar Unreal length (UU) -> metres."""
        return uu * self.s


def yaw_to_unity_deg(yaw_uu: float) -> float:
    """Unreal Yaw (about Z, up) -> Unity Y-axis rotation in degrees.

    Unreal yaw increases counter-clockwise about +Z; Unity's Y rotation is
    clockwise looking down. Semantic forward (Unreal +X) maps to Unity +Z, so
    a positive Unreal yaw becomes a negative Unity yaw.
    """
    deg = (yaw_uu / ROT_FULL) * 360.0
    return (-deg) % 360.0


def rotator_matrix(pitch_uu: float, yaw_uu: float, roll_uu: float):
    """Build a 3x3 rotation matrix (in Unreal space) from a rotator.

    Applied to brush-local vertices before the axis swap. Order matches
    Unreal's FRotationMatrix: roll (X) then pitch (Y) then yaw (Z).
    """
    cy, sy = _cs(yaw_uu)
    cp, sp = _cs(pitch_uu)
    cr, sr = _cs(roll_uu)

    # Rz(yaw) * Ry(pitch) * Rx(roll)
    rz = ((cy, -sy, 0.0), (sy, cy, 0.0), (0.0, 0.0, 1.0))
    ry = ((cp, 0.0, sp), (0.0, 1.0, 0.0), (-sp, 0.0, cp))
    rx = ((1.0, 0.0, 0.0), (0.0, cr, -sr), (0.0, sr, cr))
    return _matmul(_matmul(rz, ry), rx)


def _cs(uu: float):
    rad = (uu / ROT_FULL) * 2.0 * math.pi
    return math.cos(rad), math.sin(rad)


def _matmul(a, b):
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3))
        for i in range(3)
    )


def apply_matrix(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def unreal_light_to_rgb(hue: float, sat: float, brightness: float) -> list:
    """Convert Unreal LightHue/LightSaturation/LightBrightness to linear RGB.

    Unreal light colour is HSV-ish but with an inverted saturation channel:
    ``LightSaturation`` 255 == white (fully desaturated), 0 == fully saturated.
    Brightness scales value. All three are 0..255.
    """
    h = (hue % 256) / 255.0
    s = 1.0 - (sat / 255.0)
    v = max(0.0, min(1.0, brightness / 255.0))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return [round(r, 4), round(g, 4), round(b, 4)]
