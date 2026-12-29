from __future__ import annotations

import json
import re

from ..errors import ConvertError
from ..lands import land_of, merged, openings_of
from ..model import Component, identifier, plain

INCH = 25.4


def _inch(value: float) -> float:
    value = round(value / INCH, 7) + 0.0
    return int(value) if value == int(value) else value


def _text(value: float) -> str:
    return f"{_inch(value):.7f}".rstrip("0").rstrip(".") or "0"


def _path(loops, x: float, y: float) -> str:
    """Relative to the pad's position, y up."""
    out = []
    for loop in loops:
        points = [f"{_text(px - x)},{_text(y - py)}" for px, py in [*loop, loop[0]]]
        out.append("M " + "L ".join(points))
    return " ".join(out)


def write(part: Component) -> tuple[str, list[str]]:
    shape = part.shape
    names = [shape.pin_names.get(p.number, "") for p in shape.pads]
    seen: dict[str, object] = {}
    lost = []

    def key(number: str, name: str) -> str:
        # Wires are drawn by name, so a name that only one pad has is the better key.
        base = name if name and names.count(name) == 1 else number or "NC"
        found, i = base, 0
        while found in seen:
            i += 1
            found = f"{base}_{i}"
        return found

    apertures = 0
    for pad in shape.pads:
        land = land_of(pad)
        if not land.sides and not land.hole:
            apertures += 1
            continue
        if not land.sides <= {"F", "B"}:
            raise ConvertError(f"pad {pad.number}: SVG-PCB has copper on the top and bottom only")
        x, y = (land.hole.x, land.hole.y) if land.hole else (pad.x, pad.y)
        layers = [f"{s}.Cu" for s in "FB" if s in land.sides]
        layers += [f"{s}.Mask" for s in "FB" if f"{s}.Mask" in openings_of(pad.layers)
                   or (not part.openings and s in land.sides)]  # fmt: skip
        loops = merged(land.regions) if land.sides else [land.hole.loop]
        name = key(pad.number, shape.pin_names.get(pad.number, ""))
        entry: dict[str, object] = {
            "shape": _path(loops, x, y), "pos": [_inch(x), _inch(-y)], "layers": layers,
            "index": int(pad.number) if re.fullmatch(r"[1-9][0-9]{0,8}", pad.number)
            else pad.number,
        }  # fmt: skip
        if land.hole and land.hole.round:
            entry["drill"] = {"diameter": _inch(land.hole.width), "start": "F.Cu", "end": "B.Cu",
                              "plated": pad.plated}  # fmt: skip
        seen[name] = entry
        if land.hole and not land.hole.round:
            seen[f"{name}_{'plated' if pad.plated else 'bare'}_cut"] = {
                "shape": _path([land.hole.loop], x, y), "pos": entry["pos"],
                "layers": ["outline", "Thru.Hole"], "index": entry["index"],
            }  # fmt: skip
    if apertures:
        lost.append(f"{apertures} mask or paste pads without copper")
    if any(n.endswith("Paste") for p in shape.pads for n in p.layers):
        lost.append("paste openings")
    if shape.courtyard:
        lost.append("the courtyard")
    if part.marks:
        lost.append("silkscreen lines")
    rows = ",\n".join(
        f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
        for k, v in seen.items()
    )
    word = identifier(part.name)
    return f"// {plain(part.name)}, inches\nconst {word} = footprint({{\n{rows}\n}});\n", lost


__all__ = ["write"]
