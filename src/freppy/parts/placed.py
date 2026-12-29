from __future__ import annotations

from ..models import Design, Pad, PartShape
from .errors import PartError
from .kicad import COURTYARD_MARGIN, pad_extent
from .outline import turn

_FLIP = {"F": "B", "B": "F"}


def _flip(layer: str) -> str:
    side, _, kind = layer.partition(".")
    return f"{_FLIP.get(side, side)}.{kind}"


def _mirrored(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return [(x, -y + 0.0) for x, y in points]


def shape_of(design: Design, ref: str | None, source: str) -> PartShape:
    """Lift one placed part off its board, back into its own frame seen from the front."""
    pads = design.board.pads if design.board else []
    refs = list(dict.fromkeys(p.ref for p in pads if p.ref))
    if ref is None:
        if len(refs) != 1:
            names = ", ".join(refs[:20]) or "none"
            raise PartError(f"{design.name}: choose one component with '#REF' (found: {names})")
        ref = refs[0]
    part = design.part(ref)
    own = [p for p in pads if p.ref == ref]
    if part is None or not own:
        raise PartError(f"{design.name}: no component {ref[:80]!r} with pads")
    warnings = []
    at = part.placement
    if at is None:
        warnings.append("the component has no placement; board coordinates are kept")
    x0, y0, angle = (at.x, at.y, at.rotation) if at else (0.0, 0.0, 0.0)
    bottom = at is not None and at.side == "bottom"
    if bottom:
        warnings.append("taken from the bottom side and mirrored to the front")

    out: list[Pad] = []
    for pad in own:
        x, y = turn(pad.x - x0, pad.y - y0, -angle)
        local = pad.model_copy(
            deep=True,
            update={
                "ref": "", "net": None, "x": round(x, 6) + 0.0, "y": round(y, 6) + 0.0,
                "rotation": round(pad.rotation - angle, 6) % 360,
            },
        )  # fmt: skip
        if bottom:
            local.y = -local.y + 0.0
            local.rotation = -local.rotation % 360
            local.polygons = [_mirrored(p) for p in local.polygons]
            local.drill_offset = _mirrored([local.drill_offset])[0]
            local.layers = [_flip(n) for n in local.layers]
        out.append(local)
    warnings.append(f"no courtyard read, pad extent plus {COURTYARD_MARGIN} mm is used")
    return PartShape(
        name=ref,
        pads=out,
        courtyard=pad_extent(out, COURTYARD_MARGIN),
        pin_names={p.number: p.name for p in part.pins if p.name and p.name != p.number},
        mpn=part.mpn,
        source=source,
        warnings=warnings,
    )
