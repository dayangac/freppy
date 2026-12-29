from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass

from ..ingest.pad_shapes import read_pad
from ..models import Design, Label, Pad, Part, Placement, Zone
from ..parts.kicad import find_footprint, graphic_path
from ..parts.outline import turn
from .sexpr import Raw, n, node, nodes
from .source import board_tree, read_footprint
from .zones import outline, same_outline

_LIBRARY_NAME = re.compile(r"[^/\\:#\x00]+:[^/\\:#\x00]+")
_TEXTS = ("property", "fp_text")
_HEADER = {"version", "generator", "generator_version", "layer", "uuid", "at", "pad", "tstamp"}
_POINTS = {"start", "end", "mid", "center", "xy"}
_CLOSE = 0.002


@dataclass
class Template:
    """A footprint as KiCad stored it, in the frame of a part on its final side."""

    tree: list
    rotation: float
    origin: tuple[float, float] | None

    @property
    def body(self) -> list:
        return [i for i in self.tree[2:] if not (isinstance(i, list) and i[0] in _HEADER)]


def _number(value: float) -> Raw:
    return Raw(f"{round(value, 6) + 0.0:.6f}".rstrip("0").rstrip("."))


def _property(tree: list, name: str) -> list | None:
    return next((p for p in nodes(tree, "property") if p[1:2] == [name] and len(p) > 2), None)


def _placed(tree: list, wanted: str) -> list | None:
    """The footprint that the board loader calls `wanted`; repeated references get a number."""
    seen: set[str] = set()
    for item in nodes(tree, "footprint"):
        ref = _property(item, "Reference")
        base = (ref[2] if ref else "") or "unnamed"
        name, count = base, 1
        while name in seen:
            count += 1
            name = f"{base}_{count}"
        if name == wanted:
            return item
        seen.add(name)
    return None


def _from_source(design: Design, part: Part, side: str) -> Template | None:
    tree = _placed(board_tree(design) or [], part.ref)
    if tree is None or tree[1] != part.footprint:
        return None
    layer, at = node(tree, "layer"), node(tree, "at")
    if not layer or layer[1] != f"{side}.Cu" or not at:
        return None
    values = [float(v) for v in at[1:4]]
    return Template(copy.deepcopy(tree), values[2] if len(values) > 2 else 0.0, tuple(values[:2]))


def _from_library(part: Part, side: str) -> Template | None:
    if not part.footprint or not _LIBRARY_NAME.fullmatch(part.footprint):
        return None
    path = find_footprint(*part.footprint.split(":"))
    tree = read_footprint(path) if path else None
    if tree is None:
        return None
    if side == "B":
        _flip(tree)
    return Template(tree, 0.0, None)


def _flip(tree: list) -> None:
    """Mirror a front footprint top to bottom, as KiCad does when a part goes to the back."""
    name = tree[0]
    if name in _POINTS or (name in ("offset", "rect_delta") and len(tree) == 3):
        tree[2] = _number(-float(tree[2]))
    elif name == "at":
        tree[2:] = [_number(-float(v)) for v in tree[2:]]
    elif name in ("layer", "layers"):
        tree[1:] = [_other_side(v) if isinstance(v, str) else v for v in tree[1:]]
    elif name == "chamfer":
        swap = {"top": "bottom", "bottom": "top"}
        tree[1:] = [Raw("_".join(swap.get(w, w) for w in v.split("_"))) for v in tree[1:]]
    elif name == "effects":
        justify = node(tree, "justify")
        if justify is None:
            tree.append(n("justify", Raw("mirror")))
        elif "mirror" in justify:
            justify.remove("mirror")
        else:
            justify.append(Raw("mirror"))
    for item in tree:
        if isinstance(item, list) and item and name != "model":
            _flip(item)


def _other_side(layer: str) -> str:
    swapped = {"F.": "B.", "B.": "F."}.get(layer[:2])
    return type(layer)(swapped + layer[2:]) if swapped else layer


def _same_pad(ours: Pad, theirs: Pad, turned: float) -> bool:
    spin = (ours.rotation - turned - theirs.rotation) % 360
    if ours.number != theirs.number or min(spin, 360 - spin) > 0.01:
        return False
    if len(ours.polygons) != len(theirs.polygons) or ours.plated != theirs.plated:
        return False

    def sizes(p: Pad) -> list[float]:
        found = [p.width, p.height, p.corner, p.drill or 0, p.drill_height or p.drill or 0]
        return found + list(p.drill_offset if p.drill else (0, 0))

    def sides(p: Pad) -> list[bool]:
        return [
            bool({f"{side}.{kind}", f"*.{kind}", f"F&B.{kind}"} & set(p.layers))
            for side in "FB"
            for kind in ("Cu", "Paste")
        ]

    if not all(_covers(a, b) and _covers(b, a)
               for a, b in zip(ours.polygons, theirs.polygons, strict=True)):  # fmt: skip
        return False
    close = all(abs(a - b) <= 0.006 for a, b in zip(sizes(ours), sizes(theirs), strict=True))
    return close and (not ours.plated or sides(ours) == sides(theirs))


def _covers(loop: list, other: list) -> bool:
    return all(any(math.dist(p, q) <= 0.006 for q in other) for p in loop)


def _stored_pads(template: Template) -> list[tuple[list, Pad]]:
    found = []
    for item in nodes(template.tree, "pad"):
        item = copy.deepcopy(item)
        at = node(item, "at")
        # A placed pad stores its angle on the board; the part frame needs it without the turn.
        angle = (float(at[3]) if len(at) > 3 else 0.0) - template.rotation
        at[3:] = [_number(angle)]
        pad = read_pad(item)
        if pad:
            found.append((item, pad))
    return found


@dataclass
class Match:
    template: Template
    pads: list[list | None]
    complete: bool


def match(
    design: Design, part: Part, pads: list[Pad], local: list[tuple[float, float]], at: Placement
) -> Match | None:
    """The stored footprint of a part, if its numbered pads still sit where the board has them."""
    side = "B" if at.side == "bottom" else "F"
    for template in (_from_source(design, part, side), _from_library(part, side)):
        if template is None:
            continue
        stored = _stored_pads(template)
        free = set(range(len(stored)))
        chosen: list[list | None] = []
        placed = True
        for pad, xy in zip(pads, local, strict=True):
            near = [
                i for i in free
                if stored[i][1].number == pad.number
                and math.dist((stored[i][1].x, stored[i][1].y), xy) <= _CLOSE
            ]
            placed &= bool(near) or not pad.number
            same = next((i for i in near if _same_pad(pad, stored[i][1], at.rotation)), None)
            use = same if same is not None else next(iter(near), None)
            free.discard(use)
            chosen.append(stored[same][0] if same is not None else None)
        if placed and (any(p.number for p in pads) or any(chosen) or not (stored or pads)):
            return Match(template, chosen, not free and None not in chosen)
    return None


def drawings(
    template: Template, part: Part, at: Placement, zones: list[Zone], notes: list[str]
) -> list:
    """Everything but the pads, moved to where the part is now.

    Keep-outs written here are taken out of `zones`, so that none is written twice.
    """
    out = []
    spin = at.rotation - template.rotation
    for item in copy.deepcopy(template.body):
        if not isinstance(item, list):
            continue
        if item[0] in _TEXTS:
            _turn_text(item, spin)
            _rename(item, part, template)
        elif item[0] == "attr":
            item[:] = [v for v in item if v != "dnp"] + ([Raw("dnp")] if part.dnp else [])
        elif item[0].startswith("fp_") and (node(item, "layer") or [""])[-1] == "Edge.Cuts":
            _note(notes, "board edges drawn in footprints are kept in the board outline only")
            continue
        elif item[0] == "zone":
            _move(item, template, at)
            if not _claim(item, zones) and template.origin and in_model(item):
                _note(notes, "zones of moved or edited footprints are written on the board")
                continue
        elif item[0].startswith("fp_") and (node(item, "layer") or [""])[-1].endswith(".Cu"):
            _note(notes, f"{part.ref}: its footprint draws copper that our own checks do not see")
        out.append(item)
    if part.label:
        out = [i for i in out if i[:2] != ["property", "Reference"]]
        old = _property(template.tree, "Reference")
        keep = template.origin and old and node(old, "uuid")
        out.insert(0, reference(part, at, keep or n("uuid", "")))
    out += pin_texts(part, at)
    if part.dnp and not any(i[0] == "attr" for i in out):
        out.append(n("attr", Raw("dnp")))
    return out


def reference(part: Part, at: Placement, uuid: list) -> list:
    """The reference text at the place `part.label` gives on the board."""
    return _text(["property", "Reference", part.ref], part.label, at, uuid)


def pin_texts(part: Part, at: Placement) -> list[list]:
    """The pin names beside a connector. They belong to it, so they move with it in KiCad."""
    return [_text(["fp_text", Raw("user"), m.text], m, at, n("uuid", "")) for m in part.marks]


def _text(head: list, label: Label, at: Placement, uuid: list) -> list:
    back = at.side == "bottom"
    x, y = turn(label.x - at.x, label.y - at.y, -at.rotation)
    return n(
        *head,
        n("at", round(x, 6), round(y, 6), label.rotation % 360),
        n("layer", "B.SilkS" if back else "F.SilkS"),
        *([n("hide", Raw("yes"))] if label.hidden else []),
        uuid,
        n("effects", n("font", n("size", label.size, label.size), n("thickness", label.thickness)),
          *([n("justify", Raw("mirror"))] if back else [])),
    )  # fmt: skip


@dataclass(frozen=True)
class Silk:
    """One silkscreen graphic of a footprint, as a pen line in board coordinates."""

    ref: str
    layer: str
    width: float
    points: tuple[tuple[float, float], ...]
    filled: bool = False


def silkscreen(design: Design) -> list[Silk]:
    """The silkscreen graphics that the exported footprints will draw. Texts are not included."""
    found: list[Silk] = []
    groups: dict[str, list[Pad]] = {}
    for pad in design.board.pads if design.board else []:
        groups.setdefault(pad.ref, []).append(pad)
    for part in design.parts:
        at, pads = part.placement, groups.get(part.ref, [])
        if at is None:
            continue
        local = [turn(p.x - at.x, p.y - at.y, -at.rotation) for p in pads]
        stored = match(design, part, pads, local, at)
        for item in stored.template.body if stored else []:
            if not isinstance(item, list) or not item[0].startswith("fp_"):
                continue
            layer = (node(item, "layer") or ["", ""])[1]
            if not layer.endswith(".SilkS"):
                continue
            points, closed, width, filled = graphic_path(item)
            placed = [turn(x, y, at.rotation) for x, y in points + points[:1] * closed]
            if len(placed) > 1:
                line = tuple((round(at.x + x, 6), round(at.y + y, 6)) for x, y in placed)
                found.append(Silk(part.ref, str(layer), width, line, filled))
    return found


def in_model(zone: list) -> bool:
    """Whether the board model lists this zone itself; it leaves out partial keep-outs."""
    area = node(zone, "keepout")
    return area is None or (node(area, "tracks") or [""])[-1] == "not_allowed"


def _claim(zone: list, zones: list[Zone]) -> bool:
    if node(zone, "keepout") is None:
        return False
    area = outline(zone)
    for i, z in enumerate(zones):
        if z.keepout and same_outline(area, z.polygon):
            del zones[i]
            return True
    return False


def _note(notes: list[str], text: str) -> None:
    if text not in notes:
        notes.append(text)


def _turn_text(item: list, spin: float) -> None:
    if spin and (at := node(item, "at")):
        # `unlocked` may follow the angle in files from older versions.
        angle = float(at[3]) if len(at) > 3 and at[3] != "unlocked" else 0.0
        at[3:4] = [_number((angle + spin) % 360)]


def _rename(item: list, part: Part, template: Template) -> None:
    if item[1:2] == ["Reference"] and template.origin is None:
        item[2] = part.ref
    elif item[1:2] == ["Value"]:
        item[2] = part.value


def _move(item: list, template: Template, at: Placement) -> None:
    """Zones inside a placed footprint are stored in board coordinates."""
    for child in item:
        if not isinstance(child, list) or not child:
            continue
        if child[0] in _POINTS:
            x, y = float(child[1]), float(child[2])
            if template.origin:
                x, y = turn(x - template.origin[0], y - template.origin[1], -template.rotation)
            dx, dy = turn(x, y, at.rotation)
            child[1:3] = [_number(at.x + dx), _number(at.y + dy)]
        else:
            _move(child, template, at)


def renew_ids(tree: list, make) -> None:
    """Library ids would repeat for every copy of the part."""
    for i, item in enumerate(tree):
        if isinstance(item, list) and item:
            if item[0] in ("uuid", "tstamp"):
                tree[i] = make()
            else:
                renew_ids(item, make)
