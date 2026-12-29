from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict

from ....models import Pad
from ....parts import outline as o
from ..errors import ConvertError
from ..lands import Hole
from ..model import Component, Mark
from .build import bare_hole, component
from .xml import parse

SMD = {"1": "F", "16": "B"}
SILK, DOCU = {"21"}, {"51"}
COPPER = {"1", "16"}
# Without a size, Eagle's default rules make the ring a quarter of the drill, 10 to 20 mil.
RING = (0.25, 0.254, 0.508)


def _num(node: ET.Element, name: str, default: float | None = None) -> float:
    text = node.get(name)
    if text is None and default is not None:
        return default
    try:
        value = float(text or "")
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise ConvertError(f"a {node.tag} has no usable {name}")
    return value


def _turn(node: ET.Element) -> float:
    found = re.fullmatch(r"S?M?S?R(-?[\d.]+)", node.get("rot", "R0"))
    return float(found[1]) % 360 if found else 0.0


def find(content: bytes) -> list[str]:
    return list(_packages(parse(content)))


def _packages(root: ET.Element) -> dict[str, ET.Element]:
    if root.tag != "eagle":
        raise ConvertError("the file is not an Eagle library")
    found: dict[str, ET.Element] = {}
    for library in root.iter("library"):
        for node in library.iter("package"):
            name = node.get("name", "")
            key = f"{library.get('name') or 'library'}/{name}" if name in found else name
            found.setdefault(key, node)
    return found


def _pin_names(root: ET.Element, package: ET.Element) -> tuple[dict[str, str], str]:
    """Names from the devices that use the package, as far as they agree."""
    names: dict[str, set[str]] = defaultdict(set)
    users = 0
    for library in root.iter("library"):
        if package not in list(library.iter("package")):
            continue
        for device in library.iter("device"):
            if device.get("package") != package.get("name") or device.get("package3d"):
                continue
            users += 1
            for link in device.iter("connect"):
                for pad in (link.get("pad") or "").split():
                    names[pad].add((link.get("pin") or "").split("@")[0])
    agreed = {pad: next(iter(n)) for pad, n in names.items() if len(n) == 1 and next(iter(n))}
    note = ""
    if len(agreed) < len(names):
        note = f"{users} devices use this package with different pins; their names are left out"
        agreed = {}
    return agreed, note


def _smd(node: ET.Element) -> Pad:
    side = SMD.get(node.get("layer", "1"))
    if side is None:
        raise ConvertError(f"pad {node.get('name')} is on layer {node.get('layer')}")
    width, height = _num(node, "dx"), _num(node, "dy")
    corner = min(width, height) / 2 * min(max(_num(node, "roundness", 0), 0), 100) / 100
    layers = [f"{side}.Cu"]
    layers += [f"{side}.Mask"] if node.get("stop") != "no" else []
    layers += [f"{side}.Paste"] if node.get("cream") != "no" else []
    full = corner >= min(width, height) / 2 - 1e-9
    shape = "rect" if not corner else "circle" if full and width == height else (
        "oval" if full else "roundrect")  # fmt: skip
    return Pad(
        ref="", number=node.get("name", ""), x=_num(node, "x"), y=-_num(node, "y"), width=width,
        height=height, rotation=_turn(node), shape=shape, corner=corner, layers=layers,
    )  # fmt: skip


def _pad(node: ET.Element) -> tuple[Pad, bool]:
    drill = _num(node, "drill")
    size = _num(node, "diameter", 0)
    guessed = size <= 0
    if guessed:
        share, low, high = RING
        size = drill + 2 * min(max(share * drill, low), high)
    kind = node.get("shape", "round")
    width, corner, polygons, away = size, size / 2, [], 0.0
    if kind in ("long", "offset"):
        width = 2 * size
        away = size / 2 if kind == "offset" else 0.0
    elif kind == "square":
        corner = 0
    elif kind == "octagon":
        h, c = size / 2, size / 2 * math.tan(math.pi / 8)
        polygons = [[(-c, -h), (c, -h), (h, -c), (h, c), (c, h), (-c, h), (-h, c), (-h, -c)]]
        corner = 0
    turn = _turn(node)
    dx, dy = o.turn(away, 0, turn)
    layers = ["*.Cu"] + (["*.Mask"] if node.get("stop") != "no" else [])
    shape = {"square": "rect", "octagon": "custom", "round": "circle"}.get(kind, "oval")
    return Pad(
        ref="", number=node.get("name", ""), x=_num(node, "x") + dx, y=-_num(node, "y") + dy,
        width=width, height=size, rotation=turn, shape=shape, corner=corner, polygons=polygons,
        layers=layers, drill=drill, drill_offset=(-away + 0.0, 0),
    ), guessed  # fmt: skip


def _curve(a, b, degrees: float):
    if not degrees or math.dist(a, b) < 1e-9:
        return [a, b]
    # Eagle turns left for a positive curve with y up, which is the other way with y down.
    half = math.radians(degrees) / 2
    chord = math.dist(a, b)
    radius = chord / 2 / math.sin(abs(half))
    away = chord / 2 / math.tan(half)
    middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    ux, uy = (b[0] - a[0]) / chord, (b[1] - a[1]) / chord
    centre = (middle[0] + uy * away, middle[1] - ux * away)
    first = math.atan2(a[1] - centre[1], a[0] - centre[0])
    return o.sweep_points(centre, abs(radius), first, -2 * half)


def _marks(package: ET.Element) -> tuple[list[Mark], int]:
    marks, copper = [], 0
    for node in package:
        if node.tag not in ("wire", "circle", "rectangle", "polygon"):
            continue
        layer = node.get("layer", "")
        if layer in COPPER:
            copper += 1
        if layer not in SILK | DOCU:
            continue
        kind = "silk" if layer in SILK else "fab"
        width = min(max(_num(node, "width", 0.127), 0.01), 10)
        if node.tag == "wire":
            a, b = ((_num(node, f"x{i}"), -_num(node, f"y{i}")) for i in (1, 2))
            marks.append(Mark(layer=kind, points=_curve(a, b, _num(node, "curve", 0)), width=width))
        elif node.tag == "circle":
            ring = o.circle((_num(node, "x"), -_num(node, "y")), max(_num(node, "radius"), 0.001))
            marks.append(Mark(layer=kind, points=ring, width=width, closed=True))
        elif node.tag == "rectangle":
            x1, y1, x2, y2 = (_num(node, k) for k in ("x1", "y1", "x2", "y2"))
            x, y, w, h = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
            corners = [(-w, -h), (w, -h), (w, h), (-w, h)]
            points = [(x + a, -y + b) for a, b in (o.turn(*c, _turn(node)) for c in corners)]
            marks.append(Mark(layer=kind, points=points, width=0.05, closed=True))
        elif node.tag == "polygon":
            points = [(_num(v, "x"), -_num(v, "y")) for v in node.iter("vertex")]
            if len(points) > 2:
                marks.append(Mark(layer=kind, points=points, width=width, closed=True))
    return marks, copper


def convert(name: str, content: bytes, source: str) -> Component:
    root = parse(content)
    package = _packages(root).get(name)
    if package is None:
        raise ConvertError(f"no package {name[:80]!r} in the library")
    pads, guessed, warnings = [], 0, []
    for node in package:
        if node.tag == "smd":
            pads.append(_smd(node))
        elif node.tag == "pad":
            pad, guess = _pad(node)
            pads.append(pad)
            guessed += guess
        elif node.tag == "hole":
            size = _num(node, "drill")
            pads.append(bare_hole(Hole(_num(node, "x"), -_num(node, "y"), size, size)))
    if guessed:
        warnings.append(f"{guessed} pads have no size in the library; Eagle's default ring is used, "
                        "your design rules may say something else")  # fmt: skip
    marks, copper = _marks(package)
    if copper:
        warnings.append(f"{copper} copper drawings outside pads are not converted")
    names, note = _pin_names(root, package)
    if note:
        warnings.append(note)
    about = re.sub(r"<[^>]*>", " ", package.findtext("description") or "")
    return component(
        name.rpartition("/")[2] if "/" in name and name != package.get("name") else name, pads, source,
        names=names, marks=marks, warnings=warnings, description=" ".join(about.split())[:300],
        lost=["texts", "keep-out areas", "own mask and paste areas", "3D models"],
    )  # fmt: skip
