from __future__ import annotations

import json
import re

from ....models import Pad
from ..errors import ConvertError
from ..lands import NEAR, bare, land_of, merged, natural, pad_regions, sides_of, solid
from ..model import Component, identifier, plain
from ..triangles import without_openings


def _mm(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return ("0" if text in ("-0", "") else text) + "mm"


def _num(value: float) -> float:
    return round(value, 6) + 0.0


def _attrs(**values) -> str:
    out = []
    for key, value in values.items():
        if value is None:
            continue
        out.append(
            f'{key}="{value}"' if isinstance(value, str) else f"{key}={{{json.dumps(value)}}}"
        )
    return " ".join(out)


def _points(loop) -> str:
    return "[" + ", ".join(f"{{ x: {_num(x)}, y: {_num(-y)} }}" for x, y in loop) + "]"


def hints(number: str) -> list[str] | None:
    if not number:
        return None
    return [f"pin{number}" if number.isdigit() else number]


def _box(pad: Pad) -> tuple[float, float, float]:
    """Width, height and the turn that is left once quarter turns are taken out."""
    turn = pad.rotation % 180
    if min(turn, 180 - turn) < 1e-6:
        return pad.width, pad.height, 0
    if abs(turn - 90) < 1e-6:
        return pad.height, pad.width, 0
    return pad.width, pad.height, turn


def _surface(pad: Pad) -> list[str]:
    sides = sorted(sides_of(pad.layers))
    if not set(sides) <= {"F", "B"}:
        raise ConvertError(f"pad {pad.number}: tscircuit pads are on the top or the bottom")
    rows = []
    for side in sides:
        layer = {"layer": "bottom"} if side == "B" else {}
        rest = {"portHints": hints(pad.number), **layer}
        at = {"pcbX": _mm(pad.x), "pcbY": _mm(-pad.y)}
        if pad.polygons:
            try:
                loops = without_openings(merged(pad_regions(pad)))
            except ValueError:
                raise ConvertError(f"the outline of pad {pad.number} is too tangled") from None
            rows += [
                f'<smtpad shape="polygon" points={{{_points(loop)}}} {_attrs(**rest)} />'
                for loop in loops
            ]
            continue
        width, height, turn = _box(pad)
        short = min(width, height)
        size = {"width": _mm(width), "height": _mm(height)}
        if pad.corner >= short / 2 - NEAR:
            if abs(width - height) < NEAR:
                shape = {"shape": "circle", "radius": _mm(width / 2)}
            else:
                shape = {"shape": "rotated_pill" if turn else "pill", **size,
                         "radius": _mm(short / 2)}  # fmt: skip
                if turn:
                    shape["ccwRotation"] = _num(turn)
        else:
            shape = {"shape": "rotated_rect" if turn else "rect", **size}
            if turn:
                shape["ccwRotation"] = _num(turn)
            if pad.corner > NEAR:
                shape["cornerRadius"] = _mm(pad.corner)
        rows.append(f"<smtpad {_attrs(**shape, **at, **rest)} />")
    return rows


def _through(pad: Pad) -> str:
    hole = land_of(pad).hole
    at = {"pcbX": _mm(pad.x), "pcbY": _mm(-pad.y)}
    rest = {"portHints": hints(pad.number)}
    wide, high = pad.drill, pad.drill_height or pad.drill
    is_round = abs(wide - high) < NEAR
    centred = max(map(abs, pad.drill_offset)) < NEAR
    short = min(pad.width, pad.height)
    disc = pad.corner >= short / 2 - NEAR
    if not pad.polygons and disc and centred and is_round and abs(pad.width - pad.height) < NEAR:
        shape = {"shape": "circle", "holeDiameter": _mm(wide), "outerDiameter": _mm(pad.width)}
        return f"<platedhole {_attrs(**shape, **at, **rest)} />"
    turn = pad.rotation % 180
    plain_turn = min(turn, abs(turn - 90), 180 - turn) < 1e-6
    if plain_turn and not pad.polygons:
        if abs(turn - 90) < 1e-6:
            width, height, wide, high = pad.height, pad.width, high, wide
        else:
            width, height = pad.width, pad.height
        size = {"holeWidth": _mm(wide), "holeHeight": _mm(high)}
        if disc and centred and not is_round:
            shape = {"shape": "pill", "outerWidth": _mm(width), "outerHeight": _mm(height), **size}
            return f"<platedhole {_attrs(**shape, **at, **rest)} />"
        if not disc:
            shift = {"holeOffsetX": _mm(hole.x - pad.x), "holeOffsetY": _mm(pad.y - hole.y)}
            shape = {
                "shape": "circular_hole_with_rect_pad" if is_round else "pill_hole_with_rect_pad",
                **({"holeDiameter": _mm(wide)} if is_round else size),
                "rectPadWidth": _mm(width), "rectPadHeight": _mm(height),
                **({"rectBorderRadius": _mm(pad.corner)} if pad.corner > NEAR else {}),
                **({} if centred else shift),
            }  # fmt: skip
            return f"<platedhole {_attrs(**shape, **at, **rest)} />"
    if not is_round and not plain_turn:
        raise ConvertError(f"pad {pad.number}: tscircuit has no slot at {turn:g} degrees")
    loops = solid(merged(pad_regions(pad)))
    if len(loops) != 1:
        raise ConvertError(f"pad {pad.number}: its copper is in {len(loops)} pieces around a hole")
    if plain_turn and pad.polygons and abs(turn - 90) < 1e-6:
        wide, high = high, wide
    outline = [(x - hole.x, y - hole.y) for x, y in loops[0]]
    size = {"holeShape": "circle", "holeDiameter": _mm(wide)} if is_round else {
        "holeShape": "pill", "holeWidth": _mm(wide), "holeHeight": _mm(high)}  # fmt: skip
    shape = {"shape": "hole_with_polygon_pad", **size, "holeOffsetX": _mm(0), "holeOffsetY": _mm(0)}
    at = {"pcbX": _mm(hole.x), "pcbY": _mm(-hole.y)}
    return (f"<platedhole {_attrs(**shape)} padOutline={{{_points(outline)}}} "
            f"{_attrs(**at, **rest)} />")  # fmt: skip


def _hole(pad: Pad) -> str:
    hole = land_of(pad).hole
    at = {"pcbX": _mm(hole.x), "pcbY": _mm(-hole.y)}
    if hole.round:
        return f"<hole {_attrs(diameter=_mm(hole.width), **at)} />"
    turn = hole.angle % 180
    wide, high = hole.width, hole.height
    if abs(turn - 90) < 1e-6:
        wide, high, turn = high, wide, 0
    spin = {"pcbRotation": _num(turn)} if min(turn, 180 - turn) > 1e-6 else {}
    return f"<hole {_attrs(shape='pill', width=_mm(wide), height=_mm(high), **at, **spin)} />"


def write(part: Component) -> tuple[str, list[str]]:
    shape = part.shape
    rows, lost = [], []
    apertures = 0
    for pad in shape.pads:
        if pad.drill and bare(pad) and not pad.polygons:
            rows.append(_hole(pad))
        elif pad.drill:
            if not pad.plated:
                raise ConvertError(
                    f"pad {pad.number or '(no number)'} has copper around an unplated hole, "
                    "which tscircuit cannot say"
                )
            if sides_of(pad.layers) != {"F", "B"}:
                raise ConvertError(
                    f"pad {pad.number}: tscircuit has through pads on both sides only"
                )
            rows.append(_through(pad))
        elif sides_of(pad.layers):
            rows += _surface(pad)
        else:
            apertures += 1
    if apertures:
        lost.append(f"{apertures} mask or paste pads without copper")
    if part.openings:
        lost.append("own mask and paste sizes; tscircuit makes them from the pads")
    if shape.courtyard:
        rows.append(f"<courtyardoutline outline={{{_points(shape.courtyard)}}} />")
    for mark in part.marks:
        if mark.layer != "silk":
            continue
        line = mark.points + (mark.points[:1] if mark.closed else [])
        rows.append(f'<silkscreenpath route={{{_points(line)}}} strokeWidth="{_mm(mark.width)}" />')
    if any(m.layer == "fab" for m in part.marks):
        lost.append("drawings for assembly")
    numbers = {p.number for p in shape.pads if p.number}
    labels = {
        hints(k)[0]: [_label(v)] for k, v in sorted(shape.pin_names.items(), key=lambda i: natural(i[0]))
        if k in numbers and _label(v)
    }  # fmt: skip
    head = f"    pinLabels={{{json.dumps(labels, ensure_ascii=False)}}}\n" if labels else ""
    body = "\n".join(f"        {row}" for row in rows)
    word = identifier(part.name)
    word = word[0].upper() + word[1:]
    about = f"// {plain(part.name)}, millimetres\n"
    return (
        f"{about}export const {word} = (props: any) => (\n  <chip\n{head}    footprint={{\n"
        f"      <footprint>\n{body}\n      </footprint>\n    }}\n    {{...props}}\n  />\n)\n"
    ), lost


def _label(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_+/~.#-]+", "_", name).strip("_")


__all__ = ["hints", "write"]
