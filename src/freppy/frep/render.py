from __future__ import annotations

import colorsys
import zlib

import numpy as np

from .board import BoardField
from .grid import axes
from .nodes import Bounds, Union

NO_NET = (150, 150, 150)
SUBSTRATE = (24, 40, 34)


def net_colour(net: str | None) -> tuple[int, int, int]:
    """Same net name, same colour, on every run."""
    if not net:
        return NO_NET
    code = zlib.crc32(net.encode())
    hue, light, level = (code & 0xFFFF) / 65536, (code >> 16 & 0xFF) / 255, 0.55 + 0.4
    red, green, blue = colorsys.hsv_to_rgb(hue, 0.45 + 0.4 * light, level)
    return round(red * 255), round(green * 255), round(blue * 255)


def render(
    field: BoardField, layer: str, dpi: float = 300, bounds: Bounds | None = None
) -> np.ndarray:
    """An (h, w, 4) uint8 image, y down like the board. Outside the board is transparent.

    A zone without a saved fill is only tinted, because its copper is unknown.
    """
    if layer not in field.layers:
        raise ValueError(f"unknown copper layer {layer!r}; have {', '.join(field.layers)}")
    step = 25.4 / dpi
    xs, ys = axes(bounds or field.bounds(), step)
    x, y = np.meshgrid(xs, ys)
    image = np.zeros((*x.shape, 4))

    def paint(cover: np.ndarray, colour) -> None:
        a = cover[..., None]
        image[..., :3] = image[..., :3] * (1 - a) + np.asarray(colour, float) * a
        image[..., 3] = image[..., 3] * (1 - cover) + 255 * cover

    def cover(distance: np.ndarray) -> np.ndarray:
        return np.clip(0.5 - distance / step, 0, 1)

    if field.outline:
        paint(cover(field.outline.distance(x, y)), SUBSTRATE)
    for zone in field.zones:
        if layer in zone.layers and not zone.filled:
            paint(0.3 * cover(zone.node.distance(x, y)), net_colour(zone.net))
    if copper := field.layer(layer):
        d, who = copper.owner(x, y)
        colours = np.array([net_colour(leaf.tag.net) for leaf in copper.leaves], dtype=float)
        paint(cover(d), colours[who])
    if field.drills:
        holes = cover(Union(tuple(h.node for h in field.drills)).distance(x, y))
        image *= 1 - holes[..., None]
    return np.round(image).astype(np.uint8)
