from __future__ import annotations

import copy
import math

from ..ingest.geometry import cut_holes
from ..ingest.nets import unescape_net
from ..models import Zone
from .sexpr import Raw, n, node, nodes, points_node

CLOSE = 0.002
_WRITTEN = {"net", "net_name", "polygon", "filled_polygon", "fill_segments", "filled_segments"}


def outline(zone: list) -> list[tuple[float, float]]:
    """The border as the board model has it, cutouts joined in."""
    rings = [
        [(float(p[1]), float(p[2])) for p in nodes(node(poly, "pts") or [], "xy")]
        for poly in nodes(zone, "polygon")
    ]
    return cut_holes(rings[0], rings[1:]) if rings else []


def same_outline(a: list, b: list) -> bool:
    return len(a) == len(b) and all(
        math.dist(p, q) <= CLOSE for p, q in zip(a, b, strict=True)
    )


class Stored:
    """The zones of the source board, handed out to the model's zones they belong to."""

    def __init__(self, tree: list, copper: list[str]) -> None:
        names = {str(i[1]): i[2] for i in nodes(tree, "net") if len(i) > 2}
        found = [*nodes(tree, "zone"), *(z for f in nodes(tree, "footprint") for z in nodes(f, "zone"))]
        self.free = []
        for zone in found:
            layers = self._layers(zone, copper)
            if layers and node(zone, "polygon"):
                label, number = node(zone, "net_name"), node(zone, "net")
                net = label[1] if label else names.get(str(number[1])) if number else None
                keepout = node(zone, "keepout") is not None
                net = None if keepout else unescape_net(net) or None
                self.free.append((zone, outline(zone), layers, net, keepout))

    @staticmethod
    def _layers(zone: list, copper: list[str]) -> set[str]:
        found: set[str] = set()
        for name in [v for item in nodes(zone, "layer", "layers") for v in item[1:]]:
            if name == "*.Cu":
                found |= set(copper)
            elif name == "F&B.Cu":
                found |= {"F.Cu", "B.Cu"}
            elif name.endswith(".Cu"):
                found.add(str(name))
        return found

    def assign(self, zones: list[Zone], notes: list[str]) -> list[list | None]:
        """For each zone the stored one whose settings it keeps, the surest matches first."""
        out: list[list | None] = [None] * len(zones)
        free = list(self.free)
        had = bool(free)

        def fits(zone: Zone, item, shape: bool, net: bool) -> bool:
            _, border, layers, name, keepout = item
            return (
                zone.keepout == keepout
                and set(zone.layers) == layers
                and (not shape or same_outline(border, zone.polygon))
                and (not net or name == (zone.net or None))
            )

        for shape, net in ((True, True), (True, False), (False, True)):
            left = [i for i, z in enumerate(zones) if out[i] is None]
            pairs = {i: [f for f in free if fits(zones[i], f, shape, net)] for i in left}
            for i in left:
                options = [f for f in pairs[i] if any(f is g for g in free)]
                if not options:
                    continue
                exact = shape and net
                rivals = sum(any(f is options[0] for f in pairs[j]) for j in left)
                if not exact and (len(pairs[i]) > 1 or rivals > 1):
                    continue
                out[i] = options[0][0]
                free = [f for f in free if f is not options[0]]
                if not exact:
                    what = "has another outline" if net else f"was on {options[0][3] or 'no net'}"
                    notes.append(f"{_name(zones[i])} {what} in the source; its settings are kept")
        for zone, found in zip(zones, out, strict=True):
            if had and found is None and not zone.keepout:
                notes.append(f"{_name(zone)} matches no zone of the source; it has fixed settings")
        return out


def _name(zone: Zone) -> str:
    kind = "keep-out area" if zone.keepout else f"zone {zone.net or 'without a net'}"
    return f"{kind} on {', '.join(zone.layers)}"


def rewrite(stored: list, zone: Zone, net: list) -> list:
    """The stored zone with the model's net and outline, and without its old fill."""
    kept = [i for i in stored[1:] if not (isinstance(i, list) and i[0] in _WRITTEN)]
    if same_outline(outline(stored), zone.polygon):
        border = list(nodes(stored, "polygon"))
    else:
        border = [n("polygon", points_node(zone.polygon))]
    label = n("net_name", (zone.net or "") if not zone.keepout else "")
    made = copy.deepcopy([Raw("zone"), net, label, *kept, *border])
    pads = node(made, "connect_pads")
    if pads and not zone.keepout and zone.solid != (pads[1:2] == ["yes"]):
        pads[1:] = [*([Raw("yes")] if zone.solid else []), *(x for x in pads if isinstance(x, list))]
    return made
