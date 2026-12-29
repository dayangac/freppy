from __future__ import annotations

import math

MIL = 0.0254
RISE = 20.0
# Thinnest plating in a hole that IPC class 2 accepts anywhere.
PLATING_UM = 18.0


def carries(width: float, copper_um: float = 35, outer: bool = True, rise: float = RISE) -> float:
    """Amps that a track of this width in mm carries at this rise in °C, after IPC-2221."""
    area = width * copper_um / 1000 / MIL**2
    return (0.048 if outer else 0.024) * rise**0.44 * area**0.725


def width_for(amps: float, copper_um: float = 35, outer: bool = True, rise: float = RISE) -> float:
    """The narrowest track in mm that carries this current."""
    area = (amps / ((0.048 if outer else 0.024) * rise**0.44)) ** (1 / 0.725)
    return area * MIL**2 / (copper_um / 1000)


def drill_for(width: float, copper_um: float = 35) -> float:
    """The hole whose plating has the cross-section of an outer track of this width."""
    return width * copper_um / (math.pi * PLATING_UM)
