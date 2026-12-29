from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from ..machine.shapes import copper_layers
from ..models import Board, Design, Finding, Location, Machine
from .errors import finding
from .plan import Plan

Pairs = Callable[[Design, float], tuple[list, list[tuple[int, int, float]]]]
TOUCH = 1e-9
INNER = ("In1.Cu", "In2.Cu")
# The value the router gives the parts it adds for crossings on one layer.
WIRE_LINK = "wire link"


def planes_of(board: Board) -> dict[str, set[str]]:
    """Nets with a plane inside the board, and its layers."""
    found: dict[str, set[str]] = {}
    for zone in board.zones:
        if zone.net and not zone.keepout and (inner := set(zone.layers) & set(INNER)):
            found.setdefault(zone.net, set()).update(inner)
    return found


def islands(design: Design, pairs: Pairs) -> list[list]:
    """Groups of touching copper, found without looking at any net label."""
    shapes, close = pairs(design, 0.0)
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, gap in close:
        if gap <= TOUCH and "hole" not in (shapes[a].kind, shapes[b].kind):
            parent[find(a)] = find(b)
    first: dict[tuple, int] = {}
    links = {(p.ref, n): (p.ref, k) for p in design.parts if p.value == WIRE_LINK
             for k, group in enumerate(p.joined) for n in group}  # fmt: skip
    planes = planes_of(design.board)
    for i, shape in enumerate(shapes):
        if shape.kind not in ("via", "pad"):
            continue
        keys = [links[shape.ref, shape.pin]] if (shape.ref, shape.pin) in links else []
        # KiCad joins a plane to every plated hole of its net and keeps it off all others.
        if shape.net in planes and planes[shape.net] & set(shape.layers):
            keys.append((shape.net,))
        for key in keys:
            parent[find(i)] = find(first.setdefault(key, i))
    found = defaultdict(list)
    for i, shape in enumerate(shapes):
        if shape.kind != "hole":
            found[find(i)].append(shape)
    return list(found.values())


def wrong_layers(design: Design, machine: Machine) -> list[Finding]:
    """Whether the board really has the copper layers it was to have, and uses them."""
    board, wanted = design.board, machine.max_layers
    names = copper_layers(board)
    used = {t.layer for t in board.tracks} | {n for z in board.zones if z.net for n in z.layers}
    used |= {n for p in board.pads if not p.drill for n in p.layers if n in names}
    if wanted == 1:
        sides = used & {"F.Cu", "B.Cu"}
        problem = f"it has {len(board.vias)} vias" if board.vias else ""
        problem = problem or ("it has copper on both sides" if len(sides) > 1 else "")
    else:
        problem = "" if len(names) == wanted else f"it has {len(names)}"
        if not problem and (empty := sorted(set(names) - used - {"F.Cu", "B.Cu"})):
            problem = f"nothing is on {' and '.join(empty)}"
    if not problem:
        return []
    layers = f"{wanted} copper layer{'s' * (wanted > 1)}"
    return [finding("author.layers", f"This is not a board with {layers}", f"Instead {problem}.")]


def compare(plan: Plan, design: Design, pairs: Pairs) -> list[Finding]:
    """Differences between the copper as drawn and the netlist as declared."""
    if design.board is None:
        return [finding("author.no-board", "There is no board to compare with the netlist")]
    owner = plan.net_of()
    found: list[Finding] = []
    where: dict[tuple[str, str], set[int]] = defaultdict(set)
    wires = {p.ref for p in design.parts if p.value == WIRE_LINK}
    for n, island in enumerate(islands(design, pairs)):
        pins = {(s.ref, s.pin) for s in island if s.kind == "pad" and s.pin and s.ref not in wires}
        for pin in pins:
            where[pin].add(n)
        nets = sorted({owner[p] for p in pins if p in owner})
        loose = sorted(p for p in pins if p not in owner)
        spots = [Location(ref=r, pin=p, net=owner.get((r, p))) for r, p in sorted(pins)][:20]
        if len(nets) > 1:
            found.append(
                finding(
                    "author.copper-short",
                    f"Copper joins {' and '.join(nets)}",
                    f"One piece of copper touches {_names(pins)}.",
                    key="-".join(nets),
                    locations=spots,
                )
            )
        if loose and len(pins) > 1:
            found.append(
                finding(
                    "author.copper-extra",
                    f"Copper joins a pin the netlist leaves open: {_names(loose)}",
                    f"One piece of copper touches {_names(pins)}.",
                    key=_names(loose),
                    locations=spots,
                )
            )
    for net, pins in sorted(plan.nets.items()):
        absent = [p for p in pins if p not in where]
        if absent:
            found.append(
                finding(
                    "author.missing-pad",
                    f"{net} names pins with no pad on the board: {_names(absent)}",
                    key=net,
                )
            )
        groups = sorted({n for p in pins for n in where.get(p, ())})
        if len(groups) > 1:
            text = "; ".join(_names(p for p in pins if g in where.get(p, ())) for g in groups[:8])
            found.append(
                finding(
                    "author.copper-open",
                    f"{net} is in {len(groups)} separate pieces of copper",
                    f"These groups are not joined: {text}.",
                    key=net,
                    locations=[Location(ref=r, pin=p, net=net) for r, p in pins][:20],
                )
            )
    return found


def _names(pins) -> str:
    return ", ".join(f"{r}.{p}" for r, p in sorted(pins)[:12])
