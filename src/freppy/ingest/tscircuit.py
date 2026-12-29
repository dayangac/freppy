from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from freppy.models import (
    Board,
    Cite,
    Design,
    Finding,
    Location,
    Pad,
    Part,
    Pin,
    Placement,
    Severity,
    Track,
    Via,
    Zone,
)

from .errors import IngestError
from .findings import FindingIds, by_severity
from .geometry import Point, bulge_arc, circle, cut_holes, place, r6
from .nets import build_nets, pin_order
from .pad_shapes import polygon_anchor

Element = dict[str, Any]

_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "um": 1e-3, "µm": 1e-3, "in": 25.4, "mil": 0.0254}
_LENGTH = re.compile(r"^\s*([-+]?[\d.]+(?:e[-+]?\d+)?)\s*([a-zµ]*)\s*$", re.IGNORECASE)
_QUANTITIES = {
    "resistance": "Ω",
    "capacitance": "F",
    "inductance": "H",
    "frequency": "Hz",
    "voltage": "V",
    "current_rating_amps": "A",
}
_PREFIXES = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")]
_PASSIVE = {
    "simple_resistor", "simple_capacitor", "simple_inductor", "simple_diode", "simple_led",
    "simple_crystal", "simple_resonator", "simple_fuse", "simple_potentiometer", "simple_switch",
    "simple_push_button", "simple_pin_header", "simple_test_point", "simple_connector",
    "simple_mosfet", "simple_transistor",
}  # fmt: skip
_ID_KEYS = re.compile(
    r"^(source_component|pcb_component|source_port|pcb_port|source_net|"
    r"source_trace|pcb_trace)_ids?$|^connected_source_port_ids$"
)


def _num(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else default
    found = _LENGTH.match(str(value))
    if not found:
        return default
    return float(found[1]) * _MM.get(found[2].lower(), 1.0)


def _angle(value: Any) -> float:
    text = str(value or 0)
    if text.endswith("rad"):
        return math.degrees(_num(text[:-3])) % 360
    return _num(text.removesuffix("deg")) % 360


def _point(node: Any) -> Point:
    """tscircuit has y pointing up; the model has it pointing down."""
    node = node if isinstance(node, dict) else {}
    return r6(_num(node.get("x"))), r6(-_num(node.get("y")))


def _layer(value: Any) -> str:
    name = value.get("name", "") if isinstance(value, dict) else str(value or "")
    if name.startswith("inner"):
        return f"In{name[5:]}.Cu"
    return {"top": "F.Cu", "bottom": "B.Cu"}.get(name, name)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _rect(center: Point, width: float, height: float, angle: float = 0.0) -> list[Point]:
    w, h = width / 2, height / 2
    corners = [(-w, -h), (w, -h), (w, h), (-w, h)]
    return [place(x, y, center, angle) for x, y in corners]


def _box(points: list[Point]) -> tuple[Point, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    center = r6((min(xs) + max(xs)) / 2), r6((min(ys) + max(ys)) / 2)
    return center, r6(max(xs) - min(xs)), r6(max(ys) - min(ys))


def _quantity(value: float, unit: str) -> str:
    if value == 0:
        return f"0{unit}"
    for scale, prefix in _PREFIXES:
        if abs(value) >= scale * 0.9999999:
            return f"{value / scale:.6g}{prefix}{unit}"
    return f"{value / 1e-12:.6g}p{unit}"


def read_elements(path: Path) -> list[Element]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IngestError(f"{path.name} is not readable JSON: {exc}") from exc
    if isinstance(data, dict):
        data = data.get("circuitJson") or data.get("circuit_json")
    if not isinstance(data, list):
        raise IngestError(f"{path.name} is not a circuit.json file")
    elements = [e for e in data if isinstance(e, dict) and isinstance(e.get("type"), str)]
    if not any(e["type"].startswith(("source_", "pcb_")) for e in elements):
        raise IngestError(f"{path.name} is not a circuit.json file")
    return elements


class _Groups:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self._parent.setdefault(item, item)
        while self._parent[item] != item:
            self._parent[item] = self._parent[self._parent[item]]
            item = self._parent[item]
        return item

    def join(self, items: Iterable[str]) -> None:
        roots = [self.find(i) for i in items]
        for other in roots[1:]:
            self._parent[self.find(other)] = self.find(roots[0])

    def __contains__(self, item: object) -> bool:
        return item in self._parent


class Circuit:
    def __init__(self, elements: list[Element]) -> None:
        self.by_type: dict[str, list[Element]] = defaultdict(list)
        for element in elements:
            self.by_type[element["type"]].append(element)
        self.ports = self._index("source_port")
        self.pcb_ports = self._index("pcb_port")
        self.pcb_components = self._index("pcb_component")
        self.pcb_traces = self._index("pcb_trace")
        self.refs = self._refs()
        self.numbers = self._numbers()
        self.groups = self._connect()
        self.names = self._net_names()

    def _index(self, kind: str) -> dict[str, Element]:
        return {e[f"{kind}_id"]: e for e in self.by_type[kind] if f"{kind}_id" in e}

    def _refs(self) -> dict[str, str]:
        refs: dict[str, str] = {}
        used: set[str] = set()
        for component in self.by_type["source_component"]:
            key = component.get("source_component_id", "")
            base = component.get("name") or key
            name, n = base, 1
            while name in used:
                n += 1
                name = f"{base}_{n}"
            used.add(name)
            refs[key] = name
        return refs

    def _numbers(self) -> dict[str, str]:
        numbers: dict[str, str] = {}
        used: set[tuple[str, str]] = set()
        for key, port in self.ports.items():
            owner = port.get("source_component_id", "")
            number = port.get("pin_number")
            text = str(number) if number is not None else _hint_number(port.get("port_hints"))
            text = text or port.get("name") or key
            if (owner, text) in used:
                text = port.get("name") or key
            if (owner, text) in used:
                text = key
            used.add((owner, text))
            numbers[key] = text
        return numbers

    def _connect(self) -> _Groups:
        groups = _Groups()
        for kind in ("source_port", "source_net", "source_trace"):
            for element in self.by_type[kind]:
                members = [
                    element.get(f"{kind}_id"),
                    element.get("subcircuit_connectivity_map_key"),
                ]
                members += _list(element.get("connected_source_port_ids"))
                members += _list(element.get("connected_source_net_ids"))
                groups.join(m for m in members if m)
        return groups

    def _net_names(self) -> dict[str, str]:
        members: dict[str, list[str]] = defaultdict(list)
        for key in self.ports:
            members[self.groups.find(key)].append(key)
        wanted: dict[str, str] = {}
        for net in self.by_type["source_net"]:
            if name := net.get("name"):
                wanted.setdefault(self.groups.find(net["source_net_id"]), name)
        for trace in self.by_type["source_trace"]:
            root = self.groups.find(trace["source_trace_id"])
            if root not in wanted and trace.get("name"):
                wanted[root] = trace["name"]
        for root, keys in members.items():
            if root not in wanted and len(keys) > 1:
                wanted[root] = "Net-({}-{})".format(*min(self._pin_label(k) for k in keys))
        names: dict[str, str] = {}
        used: set[str] = set()
        for root, base in wanted.items():
            name, n = base, 1
            while name in used:
                n += 1
                name = f"{base}#{n}"
            used.add(name)
            names[root] = name
        return names

    def _pin_label(self, port_id: str) -> tuple[str, str]:
        port = self.ports[port_id]
        owner = port.get("source_component_id", "")
        return self.refs.get(owner, owner), port.get("name") or self.numbers[port_id]

    def net_of(self, *ids: Any) -> str | None:
        """Net of the first id that is known: a source port, net or trace, or a pcb port."""
        for key in ids:
            if key in self.pcb_ports:
                key = self.pcb_ports[key].get("source_port_id")
            known = isinstance(key, str) and key in self.groups
            if known and (name := self.names.get(self.groups.find(key))):
                return name
        return None

    def pcb_owner(self, element: Element) -> str:
        component = self.pcb_components.get(element.get("pcb_component_id", ""), {})
        return self.refs.get(component.get("source_component_id", ""), "")

    # Parts

    def parts(self) -> list[Part]:
        ports: dict[str, list[str]] = defaultdict(list)
        for key, port in self.ports.items():
            ports[port.get("source_component_id", "")].append(key)
        placed = {c.get("source_component_id"): c for c in self.by_type["pcb_component"]}
        sheets = {
            d.get("manufacturer_part_number"): urls[0]
            for d in self.by_type["source_datasheet"]
            if (urls := _list(d.get("datasheet_pdf_urls")))
        }
        parts = []
        for component in self.by_type["source_component"]:
            key = component.get("source_component_id", "")
            pcb = placed.get(key)
            mpn = component.get("manufacturer_part_number") or None
            pins = [self._pin(p, component) for p in ports[key]]
            parts.append(
                Part(
                    ref=self.refs[key],
                    value=_value(component),
                    mpn=mpn,
                    lib_id=component.get("ftype"),
                    footprint=_footprint_name(pcb),
                    datasheet=sheets.get(mpn) if mpn else None,
                    dnp=bool(component.get("do_not_place") or (pcb or {}).get("do_not_place")),
                    pins=sorted(pins, key=lambda p: pin_order(p.number)),
                    placement=_placement(pcb),
                    fields=_fields(component),
                )
            )
        return sorted(parts, key=lambda p: pin_order(p.ref))

    def _pin(self, port_id: str, component: Element) -> Pin:
        port = self.ports[port_id]
        return Pin(
            number=self.numbers[port_id],
            name=_pin_name(port),
            etype=_etype(port, component),
            no_connect=bool(port.get("do_not_connect")),
            net=self.net_of(port_id),
        )

    # Board

    def board(self) -> Board | None:
        boards = self.by_type["pcb_board"]
        pads = [self._smt_pad(e) for e in self.by_type["pcb_smtpad"]]
        pads += [self._plated_hole(e) for e in self.by_type["pcb_plated_hole"]]
        pads += [self._hole(e) for e in self.by_type["pcb_hole"]]
        if not boards and not pads:
            return None
        count = max((int(_num(b.get("num_layers"), 2)) for b in boards), default=2)
        self.copper = ["F.Cu", *(f"In{i}.Cu" for i in range(1, count - 1)), "B.Cu"]
        tracks, route_vias = self._routes()
        vias = [v for e in self.by_type["pcb_via"] if (v := self._via(e))]
        known = {(round(v.x, 3), round(v.y, 3)) for v in vias}
        vias += [v for v in route_vias if (round(v.x, 3), round(v.y, 3)) not in known]
        return Board(
            outline=[o for b in boards if (o := _board_outline(b))]
            + [o for c in self.by_type["pcb_cutout"] if (o := _shape_outline(c))],
            layers=self.copper,
            thickness=_num(boards[0].get("thickness"), 1.6) if boards else 1.6,
            pads=pads,
            tracks=tracks,
            vias=vias,
            zones=self._zones(),
        )

    def _pad_ids(self, element: Element) -> dict[str, Any]:
        port_id = self.pcb_ports.get(element.get("pcb_port_id", ""), {}).get("source_port_id")
        hints = _list(element.get("port_hints"))
        number = (
            self.numbers.get(port_id) or _hint_number(hints) or (str(hints[0]) if hints else "")
        )
        return {"ref": self.pcb_owner(element), "number": number, "net": self.net_of(port_id)}

    def _smt_pad(self, element: Element) -> Pad:
        shape = str(element.get("shape", "rect"))
        width, height = _size(element, "width", "height")
        if shape == "circle":
            width = height = 2 * _num(element.get("radius"))
        x, y = _point(element)
        pad = Pad(
            **self._pad_ids(element),
            x=x,
            y=y,
            width=width,
            height=height,
            rotation=_angle(element.get("ccw_rotation")),
            shape=_pad_shape(shape),
            layers=[_layer(element.get("layer"))],
            corner=_corner(element, shape, width, height),
        )
        if shape == "polygon":
            _use_polygon(pad, [_point(p) for p in _list(element.get("points"))])
        return pad

    def _plated_hole(self, element: Element) -> Pad:
        shape = str(element.get("shape", "circle"))
        rotation = _angle(element.get("rect_ccw_rotation") or element.get("ccw_rotation"))
        if shape == "circle":
            width = height = _num(element.get("outer_diameter"))
        elif "rect_pad_width" in element:
            width, height = _size(element, "rect_pad_width", "rect_pad_height")
        else:
            width, height = _size(element, "outer_width", "outer_height")
        x, y = _point(element)
        drill, drill_height = _hole_size(element, rotation)
        offset = {"x": element.get("hole_offset_x"), "y": element.get("hole_offset_y")}
        pad = Pad(
            **self._pad_ids(element),
            x=x,
            y=y,
            width=width,
            height=height,
            rotation=rotation,
            shape=_pad_shape(shape),
            layers=[_layer(n) for n in _list(element.get("layers"))] or ["F.Cu", "B.Cu"],
            corner=_corner(element, shape, width, height),
            drill=drill,
            drill_height=drill_height,
            # The file gives the offset along the board axes.
            drill_offset=place(*_point(offset), (0.0, 0.0), -rotation),
        )
        if shape == "hole_with_polygon_pad":
            outline = [_point(p) for p in _list(element.get("pad_outline"))]
            _use_polygon(pad, [place(px, py, (x, y), rotation) for px, py in outline])
        return pad

    def _hole(self, element: Element) -> Pad:
        x, y = _point(element)
        drill, drill_height = _hole_size(element, _angle(element.get("ccw_rotation")))
        width = drill or 0.0
        height = drill_height or width
        square = element.get("hole_shape") in ("rect", "square")
        return Pad(
            ref=self.pcb_owner(element),
            number="",
            x=x,
            y=y,
            width=width,
            height=height,
            rotation=_angle(element.get("ccw_rotation")),
            shape="rect" if square else "circle" if width == height else "oval",
            corner=0.0 if square else r6(min(width, height) / 2),
            drill=drill,
            drill_height=drill_height,
            plated=False,
        )

    def _span(self, layers: Iterable[Any]) -> list[str]:
        named = {_layer(n) for n in layers}
        at = [i for i, name in enumerate(self.copper) if name in named]
        return self.copper[at[0] : at[-1] + 1] if at else list(self.copper)

    def _via(self, element: Element, net: str | None = None) -> Via | None:
        size, drill = _num(element.get("outer_diameter")), _num(element.get("hole_diameter"))
        if not size or not drill:
            return None
        layers = _list(element.get("layers")) or [
            element.get("from_layer"),
            element.get("to_layer"),
        ]
        x, y = _point(element)
        ids = [element.get(k) for k in ("source_net_id", "source_trace_id", "pcb_trace_id")]
        ids += _list(element.get("pcb_port_ids"))
        ids += [element.get("subcircuit_connectivity_map_key")]
        net = (
            net
            or self.net_of(*ids)
            or self._trace_net(self.pcb_traces.get(element.get("pcb_trace_id"), {}))
        )
        return Via(net=net, x=x, y=y, size=size, drill=drill, layers=self._span(layers))

    def _trace_net(self, trace: Element) -> str | None:
        ids = [trace.get("source_trace_id"), trace.get("connection_name")]
        for point in _list(trace.get("route")):
            ids += [point.get("start_pcb_port_id"), point.get("end_pcb_port_id")]
        # Autorouters name their traces after the net or trace, e.g. "source_net_2_0".
        for name in (trace.get("source_trace_id"), trace.get("pcb_trace_id")):
            if found := re.match(r"source_(?:net|trace)_\d+", str(name or "")):
                ids.append(found[0])
        return self.net_of(*ids)

    def _routes(self) -> tuple[list[Track], list[Via]]:
        tracks: list[Track] = []
        vias: list[Via] = []
        for trace in self.by_type["pcb_trace"]:
            net = self._trace_net(trace)
            last: tuple[Point, str, float] | None = None
            for step in _list(trace.get("route")):
                kind = step.get("route_type")
                if kind == "via":
                    here, layer = _point(step), _layer(step.get("from_layer"))
                    after = (here, _layer(step.get("to_layer")), 0.0)
                    if via := self._via(step, net):
                        vias.append(via)
                elif kind == "through_pad":
                    here, layer = _point(step.get("start")), _layer(step.get("start_layer"))
                    after = (_point(step.get("end")), _layer(step.get("end_layer")), 0.0)
                else:
                    here, layer = _point(step), _layer(step.get("layer"))
                    after = (here, layer, _num(step.get("width")))
                if last and last[1] == layer and math.dist(last[0], here) > 1e-6:
                    (x1, y1), (x2, y2) = last[0], here
                    width = last[2] or _num(step.get("width"))
                    tracks.append(
                        Track(net=net, x1=x1, y1=y1, x2=x2, y2=y2, width=width, layer=layer)
                    )
                last = after
        return tracks, vias

    def _zones(self) -> list[Zone]:
        zones = []
        for pour in self.by_type["pcb_copper_pour"]:
            if polygon := _shape_outline(pour):
                zones.append(self._pour(pour.get("source_net_id"), pour.get("layer"), polygon))
        for area in self.by_type["pcb_keepout"]:
            if area.get("allow_traces") or area.get("warning_only"):
                continue
            if polygon := _shape_outline(area):
                layers = [_layer(n) for n in _list(area.get("layers"))]
                zones.append(Zone(layers=layers, polygon=polygon, keepout=True))
        planes = {p.get("pcb_ground_plane_id"): p for p in self.by_type["pcb_ground_plane"]}
        for region in self.by_type["pcb_ground_plane_region"]:
            plane = planes.get(region.get("pcb_ground_plane_id"), {})
            polygon = [_point(p) for p in _list(region.get("points"))]
            zones.append(self._pour(plane.get("source_net_id"), region.get("layer"), polygon))
        return zones

    def _pour(self, net_id: Any, layer: Any, polygon: list[Point]) -> Zone:
        # circuit.json holds the final copper, with clearances already cut.
        name = _layer(layer)
        return Zone(
            net=self.net_of(net_id), layers=[name], polygon=polygon, filled={name: [polygon]}
        )

    # Errors

    def locations(self, element: Element) -> list[Location]:
        center = element.get("center") or element.get("component_center")
        at = _point(center) if isinstance(center, dict) and center.get("x") is not None else None
        found: list[Location] = []
        for key, value in element.items():
            if not _ID_KEYS.match(key):
                continue
            for item in value if isinstance(value, list) else [value]:
                if location := self._locate(item):
                    found.append(location)
        found = [loc for i, loc in enumerate(found) if loc not in found[:i]]
        if at and found:
            found[0] = found[0].model_copy(update={"x": at[0], "y": at[1]})
        elif at:
            found = [Location(x=at[0], y=at[1])]
        return found

    def _locate(self, key: Any) -> Location | None:
        if key in self.refs:
            return Location(ref=self.refs[key])
        if key in self.pcb_components:
            ref = self.refs.get(self.pcb_components[key].get("source_component_id", ""))
            return Location(ref=ref) if ref else None
        port_id = self.pcb_ports.get(key, {}).get("source_port_id", key)
        if port_id in self.ports:
            ref = self.refs.get(self.ports[port_id].get("source_component_id", ""))
            return Location(ref=ref, pin=self.numbers[port_id], net=self.net_of(port_id))
        net = self.net_of(key) or self._trace_net(self.pcb_traces.get(key, {}))
        return Location(net=net) if net else None


def _hint_number(hints: Any) -> str:
    texts = [str(h) for h in _list(hints)]
    for pattern in (r"pin(\d+)", r"(\d+)", r"([A-Z]{1,2}\d+)"):
        for text in texts:
            if found := re.fullmatch(pattern, text):
                return found[1]
    return ""


def _pin_name(port: Element) -> str:
    generic = re.compile(r"(?:pin)?\d+")
    names = [str(n) for n in [port.get("name"), *_list(port.get("port_hints"))] if n]
    return next((n for n in names if not generic.fullmatch(n)), names[0] if names else "")


def _etype(port: Element, component: Element) -> str:
    rules = [
        ("do_not_connect", "no_connect"),
        ("requires_power", "power_in"),
        ("requires_ground", "power_in"),
        ("provides_power", "power_out"),
        ("provides_ground", "power_out"),
        ("is_using_open_drain", "open_collector"),
        ("is_using_open_collector", "open_collector"),
        ("is_using_open_emitter", "open_emitter"),
        ("is_using_tri_state", "tri_state"),
        ("is_bidirectional", "bidirectional"),
        ("is_gpio", "bidirectional"),
        ("is_input", "input"),
        ("is_output", "output"),
        ("is_passive", "passive"),
    ]
    found = next((etype for key, etype in rules if port.get(key)), None)
    return found or ("passive" if component.get("ftype") in _PASSIVE else "unspecified")


def _value(component: Element) -> str:
    if text := component.get("display_value"):
        return str(text)
    for key, unit in _QUANTITIES.items():
        if text := component.get(f"display_{key}"):
            return str(text)
        if isinstance(component.get(key), (int, float)):
            return _quantity(component[key], unit)
    return str(component.get("symbol_display_value") or component.get("display_name") or "")


def _fields(component: Element) -> dict[str, str]:
    known = {"type", "name", "ftype", "display_value", "manufacturer_part_number"}
    fields = {
        key: str(value)
        for key, value in component.items()
        if key not in known and not key.endswith("_id") and isinstance(value, (str, int, float))
    }
    suppliers = component.get("supplier_part_numbers")
    for name, numbers in (suppliers if isinstance(suppliers, dict) else {}).items():
        if numbers := _list(numbers):
            fields[name] = ", ".join(map(str, numbers))
    return fields


def _footprint_name(pcb: Element | None) -> str | None:
    metadata = (pcb or {}).get("metadata")
    kicad = metadata.get("kicad_footprint") if isinstance(metadata, dict) else None
    return kicad.get("footprintName") if isinstance(kicad, dict) else None


def _placement(pcb: Element | None) -> Placement | None:
    if pcb is None:
        return None
    x, y = _point(pcb.get("center"))
    side = "bottom" if _layer(pcb.get("layer")) == "B.Cu" else "top"
    return Placement(x=x, y=y, rotation=_angle(pcb.get("rotation")), side=side)


def _pad_shape(shape: str) -> str:
    if "polygon" in shape:
        return "custom"
    if "rect" in shape:
        return "rect"
    return "oval" if "pill" in shape or shape == "oval" else shape


def _size(element: Element, width: str, height: str) -> tuple[float, float]:
    return _num(element.get(width)), _num(element.get(height))


def _hole_size(element: Element, rotation: float) -> tuple[float | None, float | None]:
    """Hole size along the pad's x and y; the second is None for a round hole."""
    width = _num(element.get("hole_width")) or _num(element.get("hole_diameter"))
    height = _num(element.get("hole_height")) or width
    if "hole_ccw_rotation" in element:
        turn = (_angle(element["hole_ccw_rotation"]) - rotation) % 180
        if 45 < turn < 135:
            width, height = height, width
    if width <= 0 or height <= 0:
        return None, None
    return width, height if height != width else None


def _corner(element: Element, shape: str, width: float, height: float) -> float:
    short = min(width, height) / 2
    if shape in ("circle", "oval", "pill", "rotated_pill"):
        return r6(short)
    radius = element.get("corner_radius") or element.get("rect_border_radius")
    return r6(min(max(_num(radius), 0.0), short))


def _use_polygon(pad: Pad, loop: list[Point]) -> None:
    """Make a loop in board coordinates the pad's copper, keeping its hole in place."""
    if len(loop) < 3:
        return
    hole = place(*pad.drill_offset, (pad.x, pad.y), pad.rotation)
    pad.x, pad.y = polygon_anchor(loop)
    _, pad.width, pad.height = _box(loop)
    pad.polygons = [[_into(pad, point) for point in loop]]
    pad.corner = 0.0
    if pad.drill:
        pad.drill_offset = _into(pad, hole)


def _into(pad: Pad, point: Point) -> Point:
    return place(point[0] - pad.x, point[1] - pad.y, (0.0, 0.0), -pad.rotation)


def _board_outline(board: Element) -> list[Point]:
    if points := _list(board.get("outline")):
        return [_point(p) for p in points]
    width, height = _size(board, "width", "height")
    return _rect(_point(board.get("center")), width, height) if width and height else []


def _shape_outline(element: Element) -> list[Point]:
    shape = element.get("shape")
    if shape == "rect":
        width, height = _size(element, "width", "height")
        return _rect(_point(element.get("center")), width, height, _angle(element.get("rotation")))
    if shape == "circle":
        return circle(_point(element.get("center")), _num(element.get("radius")))
    if shape == "polygon":
        return [_point(p) for p in _list(element.get("points"))]
    if shape == "outline":
        return [_point(p) for p in _list(element.get("outline"))]
    if shape == "brep":
        brep = element.get("brep_shape") or {}
        holes = [_ring(r) for r in _list(brep.get("inner_rings"))]
        return cut_holes(_ring(brep.get("outer_ring") or {}), holes)
    return []


def _ring(ring: Element) -> list[Point]:
    vertices = _list(ring.get("vertices"))
    points: list[Point] = []
    for a, b in zip(vertices, vertices[1:] + vertices[:1], strict=True):
        points += bulge_arc(_point(a), _point(b), _num(a.get("bulge")))[:-1]
    return points


def read_circuit_json(path: Path, name: str) -> Design:
    elements = read_elements(path)
    try:
        circuit = Circuit(elements)
        parts = circuit.parts()
        return Design(
            name=name,
            format="tscircuit",
            source=str(path),
            parts=parts,
            nets=build_nets(parts),
            board=circuit.board(),
            warnings=["copper text is not represented"]
            if circuit.by_type["pcb_copper_text"]
            else [],
        )
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise IngestError(f"{path.name} does not follow the circuit-json schema: {exc}") from exc


def tscircuit_errors(path: Path) -> list[Finding]:
    elements = read_elements(path)
    circuit = Circuit(elements)
    ids = FindingIds()
    findings = []
    for element in elements:
        rule = element["type"]
        if not rule.endswith("_error"):
            continue
        message = str(element.get("message") or rule.replace("_", " "))
        locations = circuit.locations(element)
        findings.append(
            Finding(
                id=ids.make(rule, message, *(loc.model_dump_json() for loc in locations)),
                rule=rule,
                severity=Severity.error,
                title=message.splitlines()[0][:200],
                detail=message,
                locations=locations,
                evidence=[Cite(source=path.name, quote=message)],
                origin="native",
            )
        )
    return by_severity(findings)
