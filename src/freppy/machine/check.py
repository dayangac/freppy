from __future__ import annotations

import hashlib

from ..models import Design, Finding, Location, Machine, Severity
from .profiles import edge_limit
from .shapes import (
    OUTER,
    Shape,
    board_shapes,
    bores,
    close_pairs,
    copper_layers,
    edge_distances,
    on_layers,
    outline_edges,
    pad_nets,
    pad_ring,
)

# KiCad lets 0.0005 mm pass, and its router uses that up.
SLACK = 5.1e-4
# At the board edge it lets nothing pass; this only absorbs rounding.
EDGE_SLACK = 5e-7
# What KiCad applies when a maker publishes no distance from copper to a hole.
KICAD_HOLE_GAP = 0.25


def _mm(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") + " mm"


class _Report:
    def __init__(self, machine: Machine) -> None:
        self.machine = machine
        self.worst: dict[tuple, tuple[float, Finding, int]] = {}

    def add(
        self, rule, key, value, title, detail, places=(), severity=Severity.error, cited=True
    ) -> None:
        """Keep one finding per rule and key: the one with the lowest `value`."""
        old = self.worst.get((rule, key))
        count = (old[2] if old else 0) + 1
        if old and old[0] <= value:
            self.worst[rule, key] = (old[0], old[1], count)
            return
        digest = hashlib.sha256(f"{rule}|{self.machine.name}|{key}".encode()).hexdigest()[:10]
        finding = Finding(
            id=f"{rule}-{digest}",
            rule=rule,
            severity=severity,
            title=title,
            detail=detail,
            locations=list(places),
            evidence=[self.machine.source] if cited and self.machine.source else [],
        )
        self.worst[rule, key] = (value, finding, count)

    def findings(self) -> list[Finding]:
        found = []
        for _, finding, count in self.worst.values():
            if count > 1:
                finding.detail += f" {count} places like this; the worst is shown."
            found.append(finding)
        return sorted(found, key=lambda f: (f.rule, f.id))


def _place(shape: Shape) -> Location:
    return Location(
        ref=shape.ref, pin=shape.pin or None, net=shape.net, x=shape.at[0], y=shape.at[1]
    )


def _foreign(a: Shape, b: Shape) -> bool:
    if a.kind == b.kind == "hole":
        return False
    # Split and unnumbered pads of one part are one piece of copper by design.
    if a.ref is not None and a.ref == b.ref and (a.pin == b.pin or a.net is b.net is None):
        return False
    return a.net is None or a.net != b.net


def _copper_and_holes(design: Design) -> list[Shape]:
    """Shapes without the "copper" of unplated pads that the drill removes completely."""
    pads = design.board.pads
    bare = {i for i, p in enumerate(pads) if p.drill and not p.plated and pad_ring(p) <= SLACK}
    return [s for s in board_shapes(design) if s.kind != "pad" or s.index not in bare]


def _ties(design: Design) -> dict[str, list[tuple[set[str], set[str]]]]:
    """For each part, the pads it joins on purpose and the nets they carry."""
    board = design.board
    nets: dict[tuple[str, str], set[str]] = {}
    for pad, net in zip(board.pads, pad_nets(design), strict=True):
        if net is not None:
            nets.setdefault((pad.ref, pad.number), set()).add(net)
    return {
        part.ref: [
            (set(group), set().union(*(nets.get((part.ref, n), set()) for n in group)))
            for group in part.joined
        ]
        for part in design.parts
        if part.joined
    }


def _tied(a: Shape, b: Shape, ties: dict) -> bool:
    """Whether a part joins these two on purpose; one of them must be a pad of that part."""
    for pad, other in ((a, b), (b, a)):
        if pad.kind != "pad" or pad.ref not in ties:
            continue
        for pins, nets in ties[pad.ref]:
            if pad.pin not in pins:
                continue
            if other.kind == "pad" and other.ref == pad.ref and other.pin in pins:
                return True
            if {pad.net, other.net} <= nets:
                return True
    return False


def _near_hole(a: Shape, b: Shape) -> bool:
    """One is a hole, the other copper that is neither on its net nor its own ring."""
    if (a.kind == "hole") == (b.kind == "hole"):
        return False
    hole, copper = (a, b) if a.kind == "hole" else (b, a)
    if hole.net is not None and hole.net == copper.net:
        return False
    if copper.kind != ("via" if hole.ref is None else "pad"):
        return True
    same_pad = hole.ref and hole.ref == copper.ref and hole.pin and hole.pin == copper.pin
    return not same_pad and hole.index != copper.index


def layers_used(design: Design) -> int:
    """Copper layers a board needs; KiCad always declares two, so those count only when used."""
    board = design.board
    assert board
    stack = copper_layers(board)
    if len(stack) > 2:
        return len(stack)
    used = set()
    for names in (
        *([t.layer] for t in board.tracks),
        *(z.layers for z in board.zones if not z.keepout),
        *(p.layers for p in board.pads if not p.drill),
    ):
        used |= on_layers(names, stack)
    return max(1, len(used)) if not board.vias else 2


def _size(design: Design, machine: Machine, report: _Report) -> None:
    board = design.board
    points = [p for loop in board.outline for p in loop]
    if not points or not machine.max_size:
        return
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    size = sorted((max(xs) - min(xs), max(ys) - min(ys)))
    limit = sorted(machine.max_size)
    if size[0] > limit[0] + SLACK or size[1] > limit[1] + SLACK:
        report.add(
            "machine.size", "", 0, "Board is too big for the machine",
            f"The board is {_mm(size[1])} by {_mm(size[0])}; {machine.name} takes at most "
            f"{_mm(limit[1])} by {_mm(limit[0])}.",
        )  # fmt: skip


def _holes(design: Design, machine: Machine, report: _Report) -> None:
    board = design.board
    stack = copper_layers(board)
    ring_limit = machine.min_annular
    via_limit = ring_limit if machine.min_via_annular is None else machine.min_via_annular
    items = [
        (f"{p.ref}.{p.number}", min(p.drill, p.drill_height or p.drill),
         pad_ring(p) if p.plated and on_layers(p.layers, stack) else None,
         Location(ref=p.ref, pin=p.number or None, net=p.net, x=p.x, y=p.y), ring_limit)
        for p in board.pads if p.drill
    ] + [
        (f"via on {v.net}", v.drill, (v.size - v.drill) / 2, Location(net=v.net, x=v.x, y=v.y),
         via_limit)
        for v in board.vias
    ]  # fmt: skip
    for label, drill, ring, place, limit in items:
        if drill < machine.min_drill - SLACK:
            report.add(
                "machine.drill", label, drill, f"Hole of {label} is too small",
                f"The hole is {_mm(drill)}; {machine.name} drills {_mm(machine.min_drill)} or "
                "more.", [place],
            )  # fmt: skip
        if ring is None:
            continue
        if ring <= 0 or limit is not None and ring < limit - SLACK:
            needs = f"needs {_mm(limit)}" if limit else "has no copper left to hold on to"
            report.add(
                "machine.annular", label, ring, f"Copper ring of {label} is too thin",
                f"The ring is {_mm(ring)}; {machine.name} {needs}.", [place],
            )  # fmt: skip


def _unplated(design: Design, machine: Machine, report: _Report) -> None:
    if machine.plated_holes:
        return
    board = design.board
    for v in board.vias:
        report.add(
            "machine.unplated", f"via on {v.net}", 0, f"Via on {v.net} will not conduct",
            f"{machine.name} does not plate holes, so this via joins nothing unless a wire or "
            "rivet is soldered through it.", [Location(net=v.net, x=v.x, y=v.y)],
        )  # fmt: skip
    stack = copper_layers(board)
    shapes = board_shapes(design)
    pads = [s for s in shapes if s.kind == "pad" and board.pads[s.index].drill]
    tracks = [s for s in shapes if s.kind == "track" and s.net is not None]
    touched: dict[int, set[str]] = {}
    mixed = pads + tracks
    for i, j, _ in close_pairs(mixed, 0, lambda a, b: a.net == b.net and a.kind != b.kind):
        touched.setdefault(i, set()).update(mixed[j].layers)
    for i, layers in touched.items():
        if len(layers & set(stack)) > 1:
            s = mixed[i]
            report.add(
                "machine.unplated", s.label, 0, f"{s.label} joins two layers without plating",
                f"{machine.name} does not plate holes. Solder the lead on both sides or the "
                f"{s.net} net is broken here.", [_place(s)], Severity.warning,
            )  # fmt: skip


def _gaps(design: Design, shapes: list[Shape], machine: Machine, report: _Report) -> None:
    tool = machine.tool_diameter or 0
    limit = max(machine.min_gap, tool)
    ties = _ties(design)
    if machine.min_hole_gap is not None:
        shapes = [s for s in shapes if s.kind != "hole"]
    for i, j, gap in close_pairs(
        shapes, limit - SLACK, lambda a, b: _foreign(a, b) and not _tied(a, b, ties)
    ):
        a, b = shapes[i], shapes[j]
        key = " / ".join(sorted((a.label, b.label)))
        places = [_place(a), _place(b)]
        size = "They touch" if gap <= 0 else f"The gap is {_mm(gap)}"
        if tool and gap < tool - SLACK:
            report.add(
                "machine.uncut_gap", key, gap, f"Gap between {key} stays uncut",
                f"{size}, narrower than the {_mm(tool)} tool of {machine.name}, so the copper "
                "between them is not removed and they are shorted.", places,
            )  # fmt: skip
        else:
            report.add(
                "machine.gap", key, gap, f"{key} are too close",
                f"{size}; {machine.name} needs {_mm(machine.min_gap)}.", places,
            )  # fmt: skip


def _hole_gaps(design: Design, shapes: list[Shape], machine: Machine, report: _Report) -> None:
    published = machine.min_hole_gap is not None
    limit = machine.min_hole_gap if published else KICAD_HOLE_GAP
    if published:
        needs = f"{machine.name} needs {_mm(limit)}."
    else:
        needs = f"{machine.name} publishes no limit; KiCad's default is {_mm(limit)}."
    shapes = shapes + bores(design)
    for i, j, gap in close_pairs(shapes, limit - SLACK, _near_hole):
        copper, hole = shapes[i], shapes[j]
        if copper.kind == "hole":
            copper, hole = hole, copper
        crowded = gap < machine.min_gap - SLACK
        if crowded and not published and _foreign(copper, hole):
            continue  # Already an error under the copper gap, which the maker did publish.
        name = hole.label + (f".{hole.pin}" if hole.ref and hole.pin else "")
        size = "They overlap" if gap <= 0 else f"The gap to the edge of the hole is {_mm(gap)}"
        # Layout cannot change a footprint, and common connectors sit just under some limits.
        own = bool(hole.ref) and hole.ref == copper.ref
        own_fault = own and not crowded
        report.add(
            "machine.hole_gap", hole.ref if own_fault else f"{copper.label} / {name}", gap,
            f"{copper.label} is too close to the {name}",
            f"{size}; {needs}"
            + (" The footprint of the part sets this distance." if own else ""),
            [_place(copper), _place(hole)],
            Severity.warning if own_fault or not published else Severity.error, published,
        )  # fmt: skip


def _labels(design: Design, machine: Machine, report: _Report) -> None:
    texts = [(p, p.ref, p.label) for p in design.parts if p.label and not p.label.hidden]
    texts += [(p, m.text, m) for p in design.parts for m in p.marks]
    for part, words, text in texts:
        for rule, value, limit, what in (
            ("machine.text", text.size, machine.min_text, "high"),
            ("machine.text_width", text.thickness, machine.min_text_width, "wide in the stroke"),
        ):
            if limit is not None and value < limit - SLACK:
                report.add(
                    rule, part.ref, value, f"Text {words} is too small to read",
                    f"The text is {_mm(value)} {what}; {machine.name} prints {_mm(limit)} or more.",
                    [Location(ref=part.ref, x=text.x, y=text.y)], Severity.warning,
                )  # fmt: skip


def check_machine(design: Design, machine: Machine) -> list[Finding]:
    """What this machine cannot make on this board. Zone fills are not checked."""
    report = _Report(machine)
    board = design.board
    if board is None:
        return []
    count = layers_used(design)
    if count > machine.max_layers:
        report.add(
            "machine.layers", "", 0, "Too many copper layers",
            f"The board uses {count} copper layers; {machine.name} makes {machine.max_layers}.",
        )  # fmt: skip
    _size(design, machine, report)
    _holes(design, machine, report)
    _unplated(design, machine, report)
    for t in board.tracks:
        if t.width < machine.min_track - SLACK:
            report.add(
                "machine.track", f"{t.net}|{t.layer}", t.width, f"Track on {t.net} is too thin",
                f"The track is {_mm(t.width)} wide; {machine.name} needs {_mm(machine.min_track)}.",
                [Location(net=t.net, x=(t.x1 + t.x2) / 2, y=(t.y1 + t.y2) / 2)],
            )  # fmt: skip
    shapes = _copper_and_holes(design)
    _gaps(design, shapes, machine, report)
    _hole_gaps(design, shapes, machine, report)
    _labels(design, machine, report)
    edges = outline_edges(board)
    limit = edge_limit(machine)
    needs = f"{machine.name} needs" if machine.edge_clearance is not None else "KiCad asks for"
    copper = [s for s in shapes if s.kind != "hole" and s.layers & (set(OUTER) | set(board.layers))]
    if len(edges):
        for s, d in zip(copper, edge_distances(copper, edges), strict=True):
            if d < limit - EDGE_SLACK:
                what = "crosses the board edge" if d <= 0 else f"is {_mm(d)} from the board edge"
                report.add(
                    "machine.edge", s.label, d, f"{s.label} is too close to the board edge",
                    f"{s.label} {what}; {needs} {_mm(limit)}.", [_place(s)],
                    Severity.error if machine.edge_clearance is not None or d <= 0 else Severity.warning,
                    cited=machine.edge_clearance is not None,
                )  # fmt: skip
    return report.findings()
