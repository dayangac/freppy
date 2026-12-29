from __future__ import annotations

import itertools
import math
import re

from ..models import PartShape
from .plan import PlanPart, box
from .schemas import Dimension, PartNeed

# Half of 0.1 inch rounding: a 5.08 mm grid is commonly sold as 5 mm.
PITCH_ROOM, HOLE_ROOM, BODY_ROOM = 0.1, 0.35, 0.3
_NUMBER = r"(\d+(?:\.\d+)?)\s*mm"
_PITCH = re.compile(
    rf"{_NUMBER}[\s-]*(?:(?:lead|pin|pad|hole|contact)s?[\s-]*)?(?:pitch|spacing|spaced|apart)\b"
    rf"|(?:pitch|spacing)\s*(?:of|is|=|:)?\s*{_NUMBER}",
    re.IGNORECASE,
)
_LIMIT_BEFORE = re.compile(
    r"(?:no|not)\s+(?:larger|bigger|more|wider|over|exceed\w*)(?:\s+than)?|at\s+most|up\s+to|under|below"
    r"|within|max(?:imum)?\.?|smaller\s+than|less\s+than|must\s+fit(?:\s+(?:in|into|on|inside))?|<=?|≤",
    re.IGNORECASE,
)
_LIMIT_AFTER = re.compile(r"\s*(?:board\s*)?\(?(?:or\s+(?:smaller|less)|max(?:imum)?\b|at\s+most)", re.IGNORECASE)


def is_upper_limit(text: str, start: int, end: int) -> bool:
    """Whether the size at text[start:end] is worded as a limit."""
    before = re.split(r"[.;\n](?!\d)", text[max(0, start - 45) : start])[-1]
    return bool(_LIMIT_BEFORE.search(before) or _LIMIT_AFTER.match(text[end:]))


def pitch(shape: PartShape) -> float | None:
    """The smallest spacing between two differently numbered pads."""
    pads = [p for p in shape.pads if p.number and p.plated]
    gaps = [
        math.dist((a.x, a.y), (b.x, b.y)) for a, b in itertools.combinations(pads, 2)
        if a.number != b.number
    ]  # fmt: skip
    gaps = [g for g in gaps if g > 0.05]
    return round(min(gaps), 3) if gaps else None


def in_text(text: str, mm: float) -> bool:
    return any(abs(float(n) - mm) < 1e-6 for n in re.findall(_NUMBER, text, re.IGNORECASE))


def forgotten(text: str, needs: list[PartNeed]) -> list[str]:
    """Spacings the text states and no part was given."""
    given = {d.mm for n in needs for d in n.dimensions if d.kind == "pitch"}
    stated = {float(a or b): m for m in _PITCH.finditer(text) for a, b in [m.groups()]}
    return [
        f"dimensions: you or the description say {m[0].strip()!r}. Add it as a pitch to the part it "
        "belongs to"
        for value, m in stated.items() if not any(abs(value - g) < 1e-6 for g in given)
    ]  # fmt: skip


def mismatch(part: PlanPart, wanted: list[Dimension]) -> str:
    """How the footprint differs from the stated sizes, or an empty string."""
    for want in wanted:
        if want.kind == "pitch":
            have = pitch(part.shape)
            if have is not None and abs(have - want.mm) > PITCH_ROOM:
                return f"its pads are {have:g} mm apart, not {want.mm:g} mm as stated"
        elif want.kind == "hole":
            holes = sorted({p.drill for p in part.shape.pads if p.drill})
            if not any(-0.05 <= h - want.mm <= HOLE_ROOM for h in holes):
                shown = ", ".join(f"{h:g}" for h in holes) or "none"
                return f"its holes are {shown} mm, not {want.mm:g} mm as stated"
        else:
            x0, y0, x1, y1 = box(part)
            if max(x1 - x0, y1 - y0) < want.mm - BODY_ROOM:
                return (
                    f"it is {x1 - x0:.1f} x {y1 - y0:.1f} mm, smaller than the {want.mm:g} mm "
                    "body as stated"
                )
    return ""
