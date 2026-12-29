from __future__ import annotations

import math
import struct
import zlib

import numpy as np

from .board import Frame, Work, inside

MIN_DPI, MAX_DPI = 100, 4000


def size(frame: Frame, dpi: int) -> tuple[int, int]:
    return math.ceil(frame.width * dpi / 25.4 - 1e-6), math.ceil(frame.height * dpi / 25.4 - 1e-6)


def _cells(work: Work, nodes, dpi: int, mirrored: bool) -> np.ndarray:
    """The picture's lower left corner is the frame's lower left corner, which is machine zero."""
    wide, high = size(work.frame, dpi)
    step, f = 25.4 / dpi, work.frame
    left = f.x0 + f.width - wide * step if mirrored else f.x0
    top = f.y0 + f.height - high * step
    found = inside(nodes, left + step / 2, top + step / 2, step, wide, high)
    return found[:, ::-1] if mirrored else found


def traces(work: Work, layer: str, dpi: int) -> np.ndarray:
    """White is copper that stays, black is milled away."""
    nodes = [c.node for c in work.board.copper if layer in c.layers]
    return _cells(work, nodes, dpi, work.mirrored(layer))


def holes(work: Work, dpi: int) -> np.ndarray:
    return ~_cells(work, [d.node for d in work.board.drills], dpi, work.turned)


def outline(work: Work, dpi: int) -> np.ndarray:
    if work.board.outline is None:
        raise ValueError("this board has no closed outline")
    return _cells(work, [work.board.outline], dpi, work.turned)


def png(white: np.ndarray, dpi: int) -> bytes:
    """One bit per pixel, with the resolution in the pHYs chunk, which mods reads."""
    high, wide = white.shape

    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    rows = np.zeros((high, 1 + (wide + 7) // 8), np.uint8)
    rows[:, 1:] = np.packbits(white, axis=1)
    per_metre = round(dpi / 0.0254)
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 1, 0, 0, 0, 0)),
            chunk(b"pHYs", struct.pack(">IIB", per_metre, per_metre, 1)),
            chunk(b"IDAT", zlib.compress(rows.tobytes(), 6)),
            chunk(b"IEND", b""),
        ]
    )
