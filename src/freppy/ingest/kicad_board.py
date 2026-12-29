from __future__ import annotations

import math
import re
from itertools import pairwise
from pathlib import Path

from freppy.models import Board, Copper, Pad, Part, Pin, Placement, Track, Via, Zone

from .copper_drawings import joined_pads
from .errors import IngestError
from .fields import custom_fields, find_datasheet, find_mpn, is_dnp
from .geometry import Point, arc, bezier, circle, cut_holes, join_paths, place, r6
from .nets import clean_net, pin_order, split_etype, take_numbers_off, unescape_net
from .pad_shapes import drawn_copper, is_bare_hole, read_pad
from .sexpr import Sexpr, atom, atoms, child, children, numbers, parse

_SHAPES = [
    f"{p}_{s}" for p in ("gr", "fp") for s in ("line", "arc", "rect", "circle", "poly", "curve")
]
_TEXTS = [f"{p}_{s}" for p in ("gr", "fp") for s in ("text", "text_box")]
_TEXTS += ["property", "table", "image", "dimension"]
_KICAD_9_BOARD = 20241229
_NUMBER = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
_XY = re.compile(rf"\(xy\s+{_NUMBER}\s+{_NUMBER}\s*\)")


def read_board(path: Path) -> tuple[Board, list[Part]]:
    return load_board(path)[:2]


def load_board(path: Path) -> tuple[Board, list[Part], list[str]]:
    """The board, its parts, and warnings about what could not be represented."""
    return parse_board(path.read_text(encoding="utf-8", errors="replace"))


def parse_board(text: str) -> tuple[Board, list[Part], list[str]]:
    root = parse(text)
    if root[0] != "kicad_pcb":
        raise IngestError("Not a KiCad board file")
    try:
        return _BoardReader(root).read()
    except (ValueError, IndexError, TypeError) as exc:
        raise IngestError(f"The board file is malformed: {exc}") from exc


def _point(node: Sexpr, name: str) -> Point:
    values = numbers(child(node, name))
    return (values[0], values[1]) if len(values) > 1 else (0.0, 0.0)


def _at(node: Sexpr) -> tuple[Point, float]:
    x, y, angle = (numbers(child(node, "at")) + [0.0, 0.0, 0.0])[:3]
    return (x, y), angle


def _points(node: Sexpr | None) -> list[Point]:
    points: list[Point] = []
    for item in children(node or [], "xy", "arc"):
        if item[0] == "xy":
            x, y = numbers(item)[:2]
            points.append((x, y))
        else:
            points += arc(_point(item, "start"), _point(item, "mid"), _point(item, "end"))
    return points


def _fill(text: str) -> tuple[str, list[Point]]:
    """Layer and outline of one saved zone fill."""
    head, _, body = text.partition("(pts")
    # Without its own name the head parses as nodes instead of staying one string.
    layer = atom(parse("(" + head.removeprefix("(filled_polygon") + ")"), "layer")
    if "(arc" in body:
        return layer, _points(parse("(pts" + body[: body.rindex(")")]))
    return layer, [(float(x), float(y)) for x, y in _XY.findall(body)]


def _shape_path(node: Sexpr) -> tuple[list[Point], bool]:
    """Points of a graphic item and whether they form a closed loop."""
    kind = node[0].split("_", 1)[1]
    if kind == "line":
        return [_point(node, "start"), _point(node, "end")], False
    if kind == "arc":
        return arc(_point(node, "start"), _point(node, "mid"), _point(node, "end")), False
    if kind == "rect":
        (x1, y1), (x2, y2) = _point(node, "start"), _point(node, "end")
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)], True
    if kind == "circle":
        center = _point(node, "center")
        return circle(center, math.dist(center, _point(node, "end"))), True
    if kind == "poly":
        return _points(child(node, "pts")), True
    if kind == "curve":
        points = _points(child(node, "pts"))
        return (bezier(points) if len(points) == 4 else points), False
    return [], False


class _BoardReader:
    def __init__(self, root: Sexpr) -> None:
        self.root = root
        self.copper = [
            name
            for entry in child(root, "layers") or []
            if isinstance(entry, list) and len(entry) > 1
            for name in [entry[1]]
            if isinstance(name, str) and name.endswith(".Cu")
        ]
        # Layer ids are not in stack order: B.Cu is 2 in newer files and 31 in older ones.
        inner = [n for n in self.copper if n not in ("F.Cu", "B.Cu")]
        inner.sort(key=pin_order)
        self.copper = ["F.Cu", *inner, "B.Cu"]
        self.net_names = {
            values[0]: values[1]
            for values in (atoms(n) for n in children(root, "net"))
            if len(values) > 1
        }
        self.pads: list[Pad] = []
        self.edges: list[list[Point]] = []
        self.loops: list[list[Point]] = []
        self.refs: set[str] = set()
        self.zones: list[Zone] = []
        self.partial_areas = 0
        self.old_fills = 0
        self.drawn: list[Copper] = []
        self.texts: list[str] = []
        self.ties: dict[str, list[list[str]]] = {}
        # Old fills must be widened by the minimum thickness; KiCad 10 no longer writes the flag.
        self.newer = max(numbers(child(root, "version")), default=0) > _KICAD_9_BOARD

    def read(self) -> tuple[Board, list[Part], list[str]]:
        parts = [self._footprint(n) for n in children(self.root, "footprint", "module")]
        self._graphics(self.root, "", (0.0, 0.0), 0.0)
        for node in children(self.root, "zone"):
            self._zone(node)
        thickness = numbers(child(child(self.root, "general") or [], "thickness"))
        board = Board(
            outline=join_paths(self.edges + [[*p, p[0]] for p in self.loops if p]),
            layers=self.copper,
            thickness=thickness[0] if thickness else 1.6,
            pads=self.pads,
            tracks=self._tracks(),
            vias=[self._via(n) for n in children(self.root, "via")],
            zones=self.zones,
            copper=self.drawn,
        )
        warnings = []
        if self.partial_areas:
            warnings.append(
                f"{self.partial_areas} rule areas that still allow tracks, such as no-pour areas, "
                "are not represented"
            )
        if self.old_fills:
            warnings.append(
                f"{self.old_fills} zones have fills in an old KiCad format, which were not read"
            )
        if self.texts:
            owners = sorted(set(self.texts) - {""}, key=pin_order)
            owners += ["the board"] if "" in self.texts else []
            warnings.append(f"copper text is not represented: {', '.join(owners)}")
        joined = joined_pads(self.drawn, self.pads, self.ties)
        for part in parts:
            part.joined = joined.get(part.ref, [])
        return board, parts, warnings

    def _net(self, node: Sexpr) -> str | None:
        values = atoms(child(node, "net"))
        if not values:
            return None
        # KiCad 10 writes only the name; older pads write "id name", tracks only the id.
        name = values[1] if len(values) > 1 else self.net_names.get(values[0])
        if name is None and not self.net_names:
            name = values[0]
        return unescape_net(name)

    def _layers(self, node: Sexpr) -> list[str]:
        names = atoms(child(node, "layers")) or atoms(child(node, "layer"))
        found: list[str] = []
        for name in names:
            side, _, kind = name.partition(".")
            if side == "*" and kind == "Cu":
                found += self.copper
            elif side in ("*", "F&B"):
                found += [f"F.{kind}", f"B.{kind}"]
            else:
                found.append(name)
        return list(dict.fromkeys(found))

    def _graphics(self, owner: Sexpr, ref: str, origin: Point, angle: float) -> None:
        """Sort graphics into board edges and copper; ignore the rest."""
        for node in children(owner, *_SHAPES):
            layers = self._layers(node)
            copper = [n for n in layers if n.endswith(".Cu")]
            if "Edge.Cuts" not in layers and not copper:
                continue
            if "Edge.Cuts" in layers:
                points, closed = _shape_path(node)
                points = [place(x, y, origin, angle) for x, y in points]
                (self.loops if closed else self.edges).append(points)
            for loop in drawn_copper(node) if copper else []:
                polygon = [place(x, y, origin, angle) for x, y in loop]
                self.drawn += [
                    Copper(ref=ref, net=self._net(node), layer=layer, polygon=polygon)
                    for layer in copper
                ]
        for node in children(owner, *_TEXTS):
            hidden = "hide" in atoms(node) or atom(node, "hide") == "yes"
            if not hidden and any(n.endswith(".Cu") for n in self._layers(node)):
                self.texts.append(ref)

    def _unique_ref(self, ref: str) -> str:
        base = ref or "unnamed"
        name, n = base, 1
        while name in self.refs:
            n += 1
            name = f"{base}_{n}"
        self.refs.add(name)
        return name

    def _footprint(self, node: Sexpr) -> Part:
        fields = {
            values[0]: values[1]
            for values in (atoms(p) for p in children(node, "property"))
            if len(values) > 1
        }
        for text in children(node, "fp_text"):
            values = atoms(text)
            if len(values) > 1 and values[0] in ("reference", "value"):
                fields[values[0].capitalize()] = values[1]
        ref = self._unique_ref(fields.get("Reference", ""))
        value = fields.get("Value", "")
        origin, angle = _at(node)
        lib_id = node[1] if len(node) > 1 and isinstance(node[1], str) else None

        self._graphics(node, ref, origin, angle)
        ties = [
            re.split(r"[\s,]+", g.strip(", ")) for g in atoms(child(node, "net_tie_pad_groups"))
        ]
        if ties := [g for g in ties if len(g) > 1]:
            self.ties[ref] = ties
        for item in children(node, "zone"):
            self._zone(item)
        pins: dict[str, Pin] = {}
        for item in children(node, "pad"):
            pad = self._pad(item, ref, origin, angle)
            if pad is None:
                continue
            self.pads.append(pad)
            if not pad.number or not (pad.drill or any(n.endswith(".Cu") for n in pad.layers)):
                continue
            etype, no_connect = split_etype(atom(item, "pintype"))
            pin = pins.setdefault(
                pad.number,
                Pin(
                    number=pad.number,
                    name=atom(item, "pinfunction"),
                    etype=etype,
                    no_connect=no_connect,
                ),
            )
            pin.net = pin.net or clean_net(pad.net)
        if self.newer:
            take_numbers_off(pins.values())
        return Part(
            ref=ref,
            value=value,
            mpn=find_mpn(fields),
            footprint=lib_id or None,
            datasheet=find_datasheet(fields),
            dnp="dnp" in atoms(child(node, "attr")) or is_dnp(value, fields),
            pins=sorted(pins.values(), key=lambda p: pin_order(p.number)),
            placement=Placement(
                x=origin[0],
                y=origin[1],
                rotation=angle % 360,
                side="bottom" if atom(node, "layer") == "B.Cu" else "top",
            ),
            fields=custom_fields(fields),
        )

    def _pad(self, node: Sexpr, ref: str, origin: Point, fp_angle: float) -> Pad | None:
        pad = read_pad(node)
        if pad is None:
            return None
        # A pad's stored angle includes the footprint's rotation, its position does not.
        (x, y), _ = _at(node)
        placed = place(x, y, origin, fp_angle)
        pad.x, pad.y = r6(placed[0] + pad.x - x), r6(placed[1] + pad.y - y)
        pad.ref = ref
        pad.net = self._net(node)
        pad.layers = self._layers(node)
        if is_bare_hole(pad):
            pad.layers = [n for n in pad.layers if not n.endswith(".Cu")]
        return pad

    def _tracks(self) -> list[Track]:
        tracks = []
        for node in children(self.root, "segment", "arc"):
            start, end = _point(node, "start"), _point(node, "end")
            points = [start, end] if node[0] == "segment" else arc(start, _point(node, "mid"), end)
            width = numbers(child(node, "width"))
            net, layer = self._net(node), atom(node, "layer")
            tracks += [
                Track(
                    net=net,
                    x1=a[0],
                    y1=a[1],
                    x2=b[0],
                    y2=b[1],
                    width=width[0] if width else 0.0,
                    layer=layer,
                )
                for a, b in pairwise(points)
            ]
        return tracks

    def _via(self, node: Sexpr) -> Via:
        x, y = _point(node, "at")
        span = [n for n in self._layers(node) if n in self.copper]
        if len(span) > 1:
            first, last = sorted((self.copper.index(span[0]), self.copper.index(span[-1])))
            span = self.copper[first : last + 1]
        size = numbers(child(node, "size")) or [0.0]
        drill = numbers(child(node, "drill")) or [0.0]
        return Via(net=self._net(node), x=x, y=y, size=size[0], drill=drill[0], layers=span)

    def _zone(self, node: Sexpr) -> None:
        layers = [n for n in self._layers(node) if n.endswith(".Cu")]
        # The first polygon is the border, any others are cutouts.
        rings = [_points(child(p, "pts")) for p in children(node, "polygon")]
        if not layers or not rings or not rings[0]:
            return
        area = child(node, "keepout")
        if area and atom(area, "tracks") != "not_allowed":
            self.partial_areas += 1
            return
        named = atoms(child(node, "net_name"))
        net = unescape_net(named[0]) if named else self._net(node)
        filled: dict[str, list[list[Point]]] = {}
        saved = list(children(node, "filled_polygon"))
        if saved and not self.newer and atom(node, "filled_areas_thickness") != "no":
            self.old_fills += 1
            saved = []
        for _, text in saved:
            layer, loop = _fill(text)
            layer = layer or layers[0]
            if layer in layers and len(loop) > 2:
                filled.setdefault(layer, []).append(loop)
        self.zones.append(
            Zone(
                filled=filled,
                net=None if area else net,
                layers=layers,
                polygon=cut_holes(rings[0], rings[1:]),
                keepout=area is not None,
                solid=area is None and atom(node, "connect_pads") == "yes",
            )
        )
