from __future__ import annotations

import math
import re

from ..models import Pad
from .errors import PartError
from .kicad import library_dirs, load_file

_NAME = re.compile(r"-(\d+)-1EP_.*_P([\d.]+)mm_EP([\d.]+)x([\d.]+)mm$")
_THERMAL = 0.02
_CENTRE = 0.15
_SIZE = 0.35


def _distance(ours: list[Pad], theirs: dict[str, Pad]) -> float | None:
    """How far two land patterns are apart, or None if they are not the same package."""
    if {p.number for p in ours} != set(theirs):
        return None
    total = 0.0
    for a in ours:
        b = theirs[a.number]
        turned = round(b.rotation / 90) % 2 == 1
        width, height = (b.height, b.width) if turned else (b.width, b.height)
        apart = math.dist((a.x, a.y), (b.x, b.y))
        size = max(abs(a.width - width), abs(a.height - height))
        limits = (_THERMAL, _THERMAL) if a is ours[-1] else (_CENTRE, _SIZE)
        if apart > limits[0] + 1e-9 or size > limits[1] + 1e-9:
            return None
        total += apart + size
    return total


def matching_footprint(pads: list[Pad], pitch: float) -> str | None:
    """The installed KiCad footprint nearest to a pattern whose last pad is a thermal pad."""
    signal, size = len(pads) - 1, sorted((pads[-1].width, pads[-1].height))
    best: list[tuple[float, int, str]] = []
    for root in library_dirs():
        for path in root.glob("Package_*.pretty/*-1EP_*.kicad_mod"):
            m = _NAME.search(path.stem)
            if not m or int(m[1]) != signal or abs(float(m[2]) - pitch) > 1e-3:
                continue
            printed = sorted((float(m[3]), float(m[4])))
            if any(abs(a - b) > _THERMAL + 1e-9 for a, b in zip(size, printed, strict=True)):
                continue
            try:
                shape = load_file(path)
            except (PartError, OSError):
                continue
            numbered = [p for p in shape.pads if p.number]
            theirs = {p.number: p for p in numbered}
            apart = _distance(pads, theirs) if len(theirs) == len(numbered) else None
            if apart is not None:
                name = f"{path.parent.stem}:{path.stem}"
                best.append((round(apart, 4), len(name), name))
    return min(best)[2] if best else None
