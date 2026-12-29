from __future__ import annotations

from dataclasses import replace

from .. import names
from ..circuit import Circuit, at
from ..packages import Package, contradicts, from_footprint, from_part_number
from ..registry import Hit, rule


def _says(package: Package) -> str:
    count = f"-{package.pins}" if package.pins else ""
    body = f" with a {package.body_mil}-mil body" if package.body_mil else ""
    return f"{package.family}{count}{body}"


@rule("package-mismatch", "Part number and footprint are different packages", "error")
def package_mismatch(c: Circuit):
    for part in c.parts:
        drawn = from_footprint(part.footprint)
        if not drawn:
            continue
        if not drawn.pins:
            pads = {p.number for p in c.pads.get(part.ref, []) if p.number}
            drawn = replace(drawn, pins=len(pads) or None)
        numbers = dict.fromkeys(filter(None, [part.mpn, part.value]))
        stated = {n: p for n in numbers if (p := from_part_number(n))}
        wrong = {n: p for n, p in stated.items() if contradicts(p, drawn)}
        if not wrong:
            continue
        number, package = next(iter(wrong.items()))
        fits = [n for n in stated if n not in wrong]
        doubt = (
            f" The other part number on this part, {fits[0]}, does fit, so one of them is out of "
            "date."
            if fits
            else ""
        )
        footprint = names.leaf((part.footprint or "").rsplit(":", 1)[-1])
        yield Hit(
            title=f"{part.ref} is a {_says(package)}, but its footprint is {_says(drawn)}",
            detail=f"The order code {number} is a {_says(package)} part. The footprint is "
            f"{footprint}, so the ordered part will not fit the pads.{doubt}",
            locations=[at(part)],
            evidence=[c.cite_part(part)],
            confidence=0.6 if fits else 0.9,
            severity="warning" if fits else "error",
        )
