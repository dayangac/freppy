from __future__ import annotations

import json
import math
import re
import uuid
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from ..checks.spacing import class_gaps
from ..frep import Circle, Polygon, Rect, Union
from ..models import Board, Design, Machine, Pad, Part, Placement, Track, Via, Zone
from ..parts.outline import turn
from .carry import Carried, ids_of
from .footprints import Match, drawings, match, pin_texts, reference, renew_ids
from .sexpr import ExportError, Raw, dump, n, node, points_node
from .zones import Stored, rewrite

VERSION = 20241229
KEEPOUT_NOTE = (
    "keep-out areas are exported as forbidding tracks, vias and copper pour; "
    "any other restriction in the source is not recorded"
)
_INNER = re.compile(r"In([1-9]|[12]\d|30)\.Cu")
_USER_LAYERS = [
    (9, "F.Adhes", "F.Adhesive"), (11, "B.Adhes", "B.Adhesive"), (13, "F.Paste", ""),
    (15, "B.Paste", ""), (5, "F.SilkS", "F.Silkscreen"), (7, "B.SilkS", "B.Silkscreen"),
    (1, "F.Mask", ""), (3, "B.Mask", ""), (17, "Dwgs.User", "User.Drawings"),
    (19, "Cmts.User", "User.Comments"), (21, "Eco1.User", "User.Eco1"),
    (23, "Eco2.User", "User.Eco2"), (25, "Edge.Cuts", ""), (27, "Margin", ""),
    (31, "F.CrtYd", "F.Courtyard"), (29, "B.CrtYd", "B.Courtyard"), (35, "F.Fab", ""),
    (33, "B.Fab", ""),
]  # fmt: skip
_PER_BOARD = {"net", "pinfunction", "pintype", "uuid", "tstamp"}
_AFTER_PADS = {"model", "embedded_fonts", "embedded_files"}
_KNOWN = {name for _, name, _ in _USER_LAYERS} | {"F.Cu", "B.Cu"}


class _Writer:
    def __init__(self, design: Design, board: Board) -> None:
        self.design = design
        self.board = board
        self.count = 0
        self.notes: list[str] = []
        # Footprints take the keep-outs they own out of this list before zones are written.
        self.zones = list(board.zones)
        self.copper = self._copper()
        self.carried = Carried(design, self.copper, self.notes)
        self.layers = set(self.copper) | _KNOWN
        self.nets = self._nets()

    def _id(self) -> list:
        # Repeatable ids keep two exports of one design identical.
        while True:
            self.count += 1
            made = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.design.name}/{self.count}"))
            if made not in self.carried.ids:
                return n("uuid", made)

    def _copper(self) -> list[str]:
        board = self.board
        named = [*board.layers, *(t.layer for t in board.tracks)]
        # Pads may list all 32 layers on a 2-layer board, so holes do not add layers to a stack.
        given = any(name.endswith(".Cu") for name in board.layers)
        pads = [p for p in board.pads if not (given and p.drill)]
        named += [n for o in (*pads, *board.vias, *board.zones) for n in o.layers]
        inner = set()
        for name in named:
            if m := _INNER.fullmatch(name):
                inner.add(int(m[1]))
            elif name.endswith(".Cu") and name not in ("F.Cu", "B.Cu", "*.Cu", "F&B.Cu"):
                raise ExportError(f"unknown copper layer {name[:40]!r}")
        # KiCad needs an unbroken, even stack.
        depth = max(inner, default=0)
        return ["F.Cu", *(f"In{i}.Cu" for i in range(1, depth + depth % 2 + 1)), "B.Cu"]

    def _nets(self) -> dict[str, int]:
        declared: dict[tuple[str, str], str] = {}
        for net in self.design.nets:
            for pin in net.nodes:
                if declared.setdefault((pin.ref, pin.pin), net.name) != net.name:
                    raise ExportError(
                        f"{pin.ref}.{pin.pin} is on both {declared[pin.ref, pin.pin]!r} "
                        f"and {net.name!r}"
                    )
        self.pad_net: dict[int, str | None] = {}
        seen = {(p.ref, p.number) for p in self.board.pads}
        for pad in self.board.pads:
            wanted = declared.get((pad.ref, pad.number)) if pad.number else None
            if pad.net and wanted and pad.net != wanted:
                raise ExportError(
                    f"pad {pad.ref}.{pad.number} is on {pad.net!r}, the netlist says {wanted!r}"
                )
            self.pad_net[id(pad)] = pad.net or wanted
        missing = sorted(f"{r}.{p}" for r, p in declared if (r, p) not in seen)
        if missing:
            raise ExportError(f"netlist pins without a pad: {', '.join(missing[:10])}")
        names = [n.name for n in self.design.nets]
        names += [n for n in self.pad_net.values() if n]
        names += [o.net for o in (*self.board.tracks, *self.board.vias, *self.board.zones) if o.net]
        unique = [n for n in dict.fromkeys(names) if n]
        return {name: i for i, name in enumerate(unique, 1)}

    def _check_layers(self, names: list[str], what: str) -> None:
        for name in names:
            side, _, kind = name.partition(".")
            if name not in self.layers and not (
                side in ("*", "F&B") and kind in ("Cu", "Mask", "Paste", "SilkS", "Adhes")
            ):
                raise ExportError(f"{what} is on unknown layer {name[:40]!r}")

    def document(self) -> str:
        ids = {name: 2 + 2 * i for i, name in enumerate(self.copper[1:-1], 1)}
        ids |= {"F.Cu": 0, "B.Cu": 2}
        layers = [[Raw(str(ids[n])), n, Raw("signal")] for n in self.copper]
        layers += [[Raw(str(i)), n, Raw("user"), *([a] if a else [])] for i, n, a in _USER_LAYERS]
        layers = self.carried.layers(layers)
        self.layers |= {str(row[1]) for row in layers}
        body = [*self._footprints(), *self._outline(), *self._tracks(), *self._zones()]
        body += self.carried.items(self.nets, self.layers)
        body += self.carried.groups(set(ids_of(body)))
        if not any(item[0] == "embedded_fonts" for item in body):
            body.append(n("embedded_fonts", Raw("no")))
        return (
            dump(
                n(
                    "kicad_pcb",
                    n("version", Raw(str(VERSION))),
                    n("generator", "freppy"),
                    n("generator_version", "9.0"),
                    n("general", n("thickness", self.board.thickness),
                       n("legacy_teardrops", Raw("no"))),
                    self.carried.paper() or n("paper", "A4"),
                    n("layers", *layers),
                    self.carried.setup() or n("setup", n("pad_to_mask_clearance", 0)),
                    n("net", Raw("0"), ""),
                    *(n("net", Raw(str(i)), name) for name, i in self.nets.items()),
                    *body,
                )
            )
            + "\n"
        )

    # Footprints

    def _footprints(self) -> list[list]:
        groups: dict[str, list[Pad]] = defaultdict(list)
        for pad in self.board.pads:
            groups[pad.ref].append(pad)
        parts = {p.ref: p for p in self.design.parts}
        lost = [p.ref for p in self.design.parts if p.pins and p.ref not in groups]
        if lost:
            raise ExportError(f"parts without pads on the board: {', '.join(lost[:10])}")
        for part in self.design.parts:
            groups.setdefault(part.ref, [])
        return [
            self._footprint(parts.get(ref) or Part(ref=ref), pads)
            for ref, pads in groups.items()
            if pads or parts[ref].placement
        ]

    def _footprint(self, part: Part, pads: list[Pad]) -> list:
        at = part.placement or Placement(x=pads[0].x, y=pads[0].y)
        side = "B" if at.side == "bottom" else "F"
        local = [turn(p.x - at.x, p.y - at.y, -at.rotation) for p in pads]
        if found := match(self.design, part, pads, local, at):
            return self._stored(part, pads, local, at, found)
        if ":" in (part.footprint or ""):
            self.notes.append(
                f"{part.ref}: {part.footprint} was not found with these pads; "
                "its drawings and courtyard are left out"
            )
        top = min((y - max(p.width, p.height) / 2 for (_, y), p in zip(local, pads, strict=True)),
                  default=0) - 1  # fmt: skip
        mirror = [n("justify", Raw("mirror"))] if side == "B" else []

        def label(name: str, value: str, y: float) -> list:
            return n(
                "property", name, value, n("at", 0, y, at.rotation), n("layer", f"{side}.Fab"),
                self._id(),
                n("effects", n("font", n("size", 1, 1), n("thickness", 0.15)), *mirror),
            )  # fmt: skip

        texts = pin_texts(part, at)
        renew_ids(texts, self._id)
        kind = "through_hole" if any(p.drill and p.plated for p in pads) else "smd"
        pins = {p.number: p for p in part.pins}
        library = part.footprint or ""
        return n(
            "footprint",
            library if ":" in library else f"freppy:{library or part.value or part.ref or 'part'}",
            n("layer", f"{side}.Cu"),
            self._id(),
            n("at", at.x, at.y, at.rotation),
            reference(part, at, self._id()) if part.label else label("Reference", part.ref, top),
            label("Value", part.value, top - 1.5),
            n("attr", Raw(kind), *([Raw("dnp")] if part.dnp else [])),
            *texts,
            *(
                self._pad(pad, xy, pins.get(pad.number), at.rotation)
                for pad, xy in zip(pads, local, strict=True)
            ),
            n("embedded_fonts", Raw("no")),
        )

    def _stored(self, part: Part, pads: list[Pad], local, at: Placement, found: Match) -> list:
        """The footprint as KiCad stored it, with the pads, nets and place this design has."""
        body = drawings(found.template, part, at, self.zones, self.notes)
        if found.template.origin is None:
            renew_ids(body, self._id)
        for item in body:
            if (own := node(item, "uuid")) and not own[1]:
                own[:] = self._id()
        if not found.complete:
            self.notes.append(f"{part.ref}: its pads differ from {part.footprint}")
        pins = {p.number: p for p in part.pins}
        written = [
            self._pad(pad, xy, pins.get(pad.number), at.rotation, stored)
            for pad, xy, stored in zip(pads, local, found.pads, strict=True)
        ]
        split = next((i for i, x in enumerate(body) if x[0] in _AFTER_PADS), len(body))
        return n(
            "footprint",
            part.footprint,
            n("layer", "B.Cu" if at.side == "bottom" else "F.Cu"),
            (found.template.origin and node(found.template.tree, "uuid")) or self._id(),
            n("at", at.x, at.y, at.rotation),
            *body[:split],
            *written,
            *body[split:],
        )

    def _pad(
        self, pad: Pad, xy: tuple[float, float], pin, rotation: float, stored: list | None = None
    ) -> list:
        what = f"pad {pad.ref}.{pad.number or '?'}"
        if min(pad.width, pad.height) <= 0:
            raise ExportError(f"{what} has no size")
        self._check_layers([n for n in pad.layers if not (pad.drill and self._absent(n))], what)
        hole = pad.drill if pad.drill and pad.drill > 0 else None
        kind = ("thru_hole" if pad.plated else "np_thru_hole") if hole else "smd"
        if stored:
            node = [i for i in stored if not (isinstance(i, list) and i[0] in _PER_BOARD)]
            place = next(i for i in node if isinstance(i, list) and i[0] == "at")
            place[3:] = [pad.rotation]
            return self._connect(node, pad, kind, pin)
        shape, extra = self._shape(pad, what)
        # KiCad places a pad by its hole and shifts the copper away from it.
        dx, dy = turn(*pad.drill_offset, pad.rotation - rotation) if hole else (0.0, 0.0)
        node = n(
            "pad", pad.number, Raw(kind), Raw(shape),
            n("at", round(xy[0] + dx, 6), round(xy[1] + dy, 6), pad.rotation),
            n("size", pad.width, pad.height) if shape != "custom" else extra.pop(0),
        )  # fmt: skip
        if hole:
            height = pad.drill_height or hole
            size = [Raw("oval"), hole, height] if height != hole else [hole]
            offset = [n("offset", -pad.drill_offset[0], -pad.drill_offset[1])]
            node.append(n("drill", *size, *(offset if any(pad.drill_offset) else [])))
        node.append(n("layers", *self._pad_layers(pad, bool(hole))))
        if hole and pad.plated:
            node.append(n("remove_unused_layers", Raw("no")))
        return self._connect(node + extra, pad, kind, pin)

    def _connect(self, node: list, pad: Pad, kind: str, pin) -> list:
        net = self.pad_net[id(pad)]
        if net and kind != "np_thru_hole":
            node.append(n("net", Raw(str(self.nets[net])), net))
        if pin and pin.name:
            node.append(n("pinfunction", pin.name))
        if pin and (pin.no_connect or pin.etype != "unspecified"):
            stay_open = pin.no_connect and pin.etype != "no_connect"
            node.append(n("pintype", pin.etype + ("+no_connect" if stay_open else "")))
        return [*node, self._id()]

    def _absent(self, layer: str) -> bool:
        return bool(_INNER.fullmatch(layer)) and layer not in self.copper

    def _pad_layers(self, pad: Pad, hole: bool) -> list[str]:
        layers = list(pad.layers) or (["*.Mask"] if hole else [])
        layers = [n for n in layers if not (hole and self._absent(n))]
        if not layers:
            raise ExportError(f"pad {pad.ref}.{pad.number} is on no layer")
        if hole and not any(n.endswith(".Cu") for n in layers):
            # Bare holes are listed on copper too, or KiCad judges clearance to them differently.
            layers = ["*.Cu", *layers]
        if self.design.format == "tscircuit" and all(n.endswith(".Cu") for n in layers):
            sides = ["*"] if hole else [n[0] for n in layers if n in ("F.Cu", "B.Cu")]
            layers += [f"{s}.Mask" for s in sides]
            layers += [f"{s}.Paste" for s in sides if not hole]
        if hole and pad.plated and set(self.copper) <= set(layers):
            layers = ["*.Cu", *(n for n in layers if not n.endswith(".Cu"))]
        return layers

    def _shape(self, pad: Pad, what: str) -> tuple[str, list[list]]:
        short = min(pad.width, pad.height)
        if loops := [p for p in pad.polygons if len(p) > 2]:
            anchor, size = self._anchor(pad, loops, what)
            w, h = size[1:]
            drawn = Circle(0, 0, w / 2) if anchor == "circle" else Rect(0, 0, w, h)
            # The anchor is copper already; repeating it would grow the pad on every round trip.
            loops = [p for p in loops if drawn.distance(*zip(*p, strict=True)).max() > 1e-3]
            return "custom", [
                size,
                n("options", n("clearance", Raw("outline")), n("anchor", Raw(anchor))),
                n("primitives", *(
                    n("gr_poly", points_node(loop), n("width", 0), n("fill", Raw("yes")))
                    for loop in loops
                )),
            ]  # fmt: skip
        if pad.shape == "circle" and abs(pad.width - pad.height) < 1e-6:
            return "circle", []
        if pad.shape in ("oval", "pill", "circle"):
            return "oval", []
        if pad.corner > 0:
            ratio = min(pad.corner / short, 0.5)
            return "roundrect", [n("roundrect_rratio", ratio)]
        return "rect", []

    def _anchor(self, pad: Pad, loops, what: str) -> tuple[str, list]:
        """KiCad adds the anchor to the copper, so it must stay inside the polygons."""
        copper = Union(tuple(Polygon((tuple(p),)) for p in loops))
        w, h = pad.width / 2, pad.height / 2
        if pad.shape == "custom":
            if pad.corner and abs(w - h) < 1e-6:
                ring = [(w * math.cos(a), w * math.sin(a)) for a in (i * math.pi / 8 for i in range(16))]
                name = "circle"
            else:
                ring = [(sx * w * t, sy * h * u) for sx in (-1, 1) for sy in (-1, 1)
                        for t, u in ((1, 1), (1, 0), (0, 1), (0.5, 1), (1, 0.5))]  # fmt: skip
                name = "rect"
            xs, ys = zip(*ring, strict=True)
            if copper.distance(xs, ys).max() <= 0.003:
                return name, n("size", pad.width, pad.height)
        room = -float(copper.distance(0.0, 0.0))
        if room < 0.001:
            raise ExportError(f"{what}: its position is not on its copper")
        size = max(math.floor(room * 2e4) / 1e4, 0.001)
        return "circle", n("size", size, size)

    # Board items

    def _outline(self) -> list[list]:
        loops = [p for p in self.board.outline if len(p) > 2]
        if not loops:
            raise ExportError("the board has no outline")
        return [
            n("gr_line", n("start", *a), n("end", *b),
               n("stroke", n("width", 0.05), n("type", Raw("default"))),
               n("layer", "Edge.Cuts"), self._id())
            for loop in loops
            for a, b in zip(loop, [*loop[1:], loop[0]], strict=True)
            if math.dist(a, b) > 1e-6
        ]  # fmt: skip

    def _net(self, name: str | None) -> list:
        return n("net", Raw(str(self.nets.get(name or "", 0))))

    def _tracks(self) -> list[list]:
        out = []
        for t in self.board.tracks:
            self._check_layers([t.layer], "a track")
            out.append(track_node(t, self._net(t.net)))
        out += [via_node(v, self.copper, self._net(v.net)) for v in self.board.vias]
        for item in out:
            kept = self.carried.track_id(item)
            item.append(n("uuid", kept) if kept else self._id())
        return out

    def _zones(self) -> list[list]:
        out = []
        stored = Stored(self.carried.tree, self.copper).assign(self.zones, self.notes)
        for z, kept in zip(self.zones, stored, strict=True):
            if len(z.polygon) < 3 or not z.layers:
                raise ExportError(f"zone on {z.net or 'no net'} has no area or layer")
            self._check_layers(z.layers, "a zone")
            if kept:
                out.append(rewrite(kept, z, self._net(None if z.keepout else z.net)))
                continue
            if z.keepout:
                out.append(self._keepout(z))
                continue
            out.append(
                n("zone", self._net(z.net), n("net_name", z.net or ""), n("layers", *z.layers),
                   self._id(), n("hatch", Raw("edge"), 0.5),
                   n("connect_pads", *([Raw("yes")] if z.solid else []), n("clearance", 0.2)),
                   n("min_thickness", 0.2),
                   n("filled_areas_thickness", Raw("no")),
                   n("fill", Raw("yes"), n("thermal_gap", 0.3),
                      n("thermal_bridge_width", 0.3)),
                   n("polygon", points_node(z.polygon)))
            )  # fmt: skip
        return out

    def _keepout(self, zone: Zone) -> list:
        no, yes = Raw("not_allowed"), Raw("allowed")
        if KEEPOUT_NOTE not in self.notes:
            self.notes.append(KEEPOUT_NOTE)
        return n(
            "zone", self._net(None), n("net_name", ""), n("layers", *zone.layers), self._id(),
            n("hatch", Raw("edge"), 0.5), n("connect_pads", n("clearance", 0)),
            n("min_thickness", 0.25), n("filled_areas_thickness", Raw("no")),
            n("keepout", n("tracks", no), n("vias", no), n("pads", yes),
               n("copperpour", no), n("footprints", yes)),
            n("polygon", points_node(zone.polygon)),
        )  # fmt: skip


def track_node(t: Track, *rest: list) -> list:
    if t.width <= 0:
        raise ExportError(f"a track on {t.layer} has no width")
    return n("segment", n("start", t.x1, t.y1), n("end", t.x2, t.y2),
             n("width", t.width), n("layer", t.layer), *rest)  # fmt: skip


def via_node(v: Via, copper: list[str], *rest: list) -> list:
    if not 0 < v.drill < v.size:
        raise ExportError(f"a via at {v.x:g}, {v.y:g} has no copper ring")
    named = [n for n in copper if n in v.layers] or copper
    whole = len(named) < 2 or (named[0] == "F.Cu" and named[-1] == "B.Cu")
    ends = [copper[0], copper[-1]] if whole else [named[0], named[-1]]
    return n("via", *([] if whole else [Raw("blind")]), n("at", v.x, v.y),
             n("size", v.size), n("drill", v.drill), n("layers", *ends), *rest)  # fmt: skip


def footprint_node(
    part: Part, pads: list[Pad], layers: list[str], used: set[str]
) -> tuple[list, list[str]]:
    """One footprint from the installed library, and what it lacks. Adds its ids to `used`."""
    board = Board(layers=layers, pads=pads)
    writer = _Writer(
        Design(name=part.ref, format="kicad", source="", parts=[part], board=board), board
    )
    writer.carried.ids = used
    made = writer._footprint(part, pads)
    used.update(ids_of(made))
    return made, writer.notes


def _rules(machine: Machine, name: str, gaps: dict[str, float]) -> str:
    annular = machine.min_annular if machine.min_via_annular is None else machine.min_via_annular
    ring = machine.min_drill + 2 * (annular or 0)
    rules = {
        "min_clearance": machine.min_gap,
        "min_track_width": machine.min_track,
        "min_through_hole_diameter": machine.min_drill,
        "min_via_annular_width": annular,
        "min_via_diameter": ring,
        "min_copper_edge_clearance": machine.edge_clearance,
        "min_hole_clearance": machine.min_hole_gap,
        "min_text_height": machine.min_text,
        "min_text_thickness": machine.min_text_width,
    }
    # A null rule would not load; KiCad uses its own default for a missing one.
    rules = {k: v for k, v in rules.items() if v is not None}
    return json.dumps(
        {
            "board": {"design_settings": {"rules": rules}},
            "meta": {"filename": name, "version": 3},
            "net_settings": {
                "classes": [
                    {
                        "name": "Default",
                        # KiCad 9 ignores a Default class without its lowest-rank priority.
                        "priority": 2147483647,
                        "clearance": machine.min_gap,
                        "track_width": machine.min_track,
                        "via_diameter": ring,
                        "via_drill": machine.min_drill,
                    },
                    *(
                        {"name": _apart(gap), "priority": rank, "clearance": gap}
                        for rank, gap in enumerate(sorted(set(gaps.values()), reverse=True))
                    ),
                ],
                "meta": {"version": 4},
                **({"netclass_assignments": {n: [_apart(g)] for n, g in gaps.items()}} if gaps else {}),
            },
        },
        indent=2,
    )


def _apart(gap: float) -> str:
    return f"High voltage {gap:g} mm"


def write_new(
    path: Path, machine: Machine | None, write: Callable[[Path], None], gaps: dict[str, float] | None = None
) -> None:
    """Have `write` make the board, and with `machine` add its rules. Never replaces a file."""
    if path.suffix != ".kicad_pcb":
        raise ExportError(f"{path.name} must end in .kicad_pcb")
    project = path.with_suffix(".kicad_pro")
    for target in (path, project) if machine else (path,):
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"{target} already exists")
    write(path)
    if machine:
        with project.open("x", encoding="utf-8", newline="\n") as f:
            f.write(_rules(machine, project.name, gaps or {}))


def write_kicad_pcb(design: Design, path: Path, machine: Machine | None = None) -> list[str]:
    """Write a new KiCad 9 board. With `machine`, also a `.kicad_pro` holding its DRC rules.

    Never replaces a file. Zones are written unfilled, so run `fill_zones` before DRC or plotting.
    Returns notes on what the file cannot say exactly, such as which rules a keep-out had.
    """
    path = Path(path)
    if path.suffix != ".kicad_pcb":
        raise ExportError(f"{path.name} must end in .kicad_pcb")
    if design.board is None:
        raise ExportError(f"{design.name} has no board")
    writer = _Writer(design, design.board)
    text = writer.document()

    def write(target: Path) -> None:
        with target.open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)

    # A design from elsewhere keeps the rules that its own project gives it.
    gaps = class_gaps(design) if machine and design.source == "author" else {}
    write_new(path, machine, write, {n: g for n, g in gaps.items() if g > machine.min_gap} if gaps else {})
    return writer.notes
