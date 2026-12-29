from __future__ import annotations

import hashlib
import itertools
from collections import defaultdict

import numpy as np

from freppy.models import Finding, Location, Severity

from .board import BoardField, Copper, Pieces
from .boxes import close_pairs, gap

# KiCad's own DRC tolerance, so shapes drawn exactly at the limit pass.
TOLERANCE = 0.0005
MERGE_RADIUS = 0.5


class _Sets:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.parent[self.find(i)] = self.find(j)


def check_field(field: BoardField, clearance: float, edge_clearance: float = 0.0) -> list[Finding]:
    """Faults provable from geometry alone, worst first."""
    pairs = _Pairs(field, clearance)
    findings = [
        *_spacing(field, pairs, clearance),
        *_outline(field, edge_clearance),
        *_connections(field, pairs),
    ]
    if field.skipped:
        findings.append(
            _finding(
                "frep_skipped",
                Severity.info,
                f"{len(field.skipped)} shapes could not be read",
                "These were left out of the geometry checks:\n" + "\n".join(field.skipped[:20]),
                [],
                [*field.skipped],
            )
        )
    rank = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}
    findings.sort(key=lambda f: (rank[f.severity], f.rule, f.id, f.detail))
    # Pads that share a number share an identity, so number the repeats.
    seen: dict[str, int] = defaultdict(int)
    for i, f in enumerate(findings):
        seen[f.id] += 1
        if seen[f.id] > 1:
            findings[i] = f.model_copy(update={"id": f"{f.id}_{seen[f.id]}"})
    return findings


def check_spacing(field: BoardField, clearance: float) -> list[Finding]:
    return _spacing(field, _Pairs(field, clearance), clearance)


def check_outline(field: BoardField, edge_clearance: float = 0.0) -> list[Finding]:
    return _outline(field, edge_clearance)


def _finding(rule, severity, title, detail, locations, identity, confidence=1.0) -> Finding:
    digest = hashlib.sha256("|".join([rule, *sorted(identity)]).encode()).hexdigest()[:12]
    return Finding(
        id=f"{rule}_{digest}",
        rule=rule,
        severity=severity,
        title=title,
        detail=detail,
        locations=locations,
        confidence=confidence,
    )


def _at(item: Copper, x: float, y: float) -> Location:
    return Location(ref=item.ref, pin=item.pin or None, net=item.net, x=round(x, 4), y=round(y, 4))


class _Pairs:
    """Item pairs that share a layer and come within `reach`, with the exact gap and site."""

    def __init__(self, field: BoardField, reach: float):
        items, pieces = field.copper, field.pieces
        names = {n: i for i, n in enumerate(dict.fromkeys(c.net for c in items))}
        self.net = np.array([names[c.net] for c in items], dtype=int)
        self.blank = names.get(None, -1)
        bit = {layer: 1 << i for i, layer in enumerate(field.layers)}
        wide = np.int64 if len(bit) < 63 else object
        mask = np.array([sum(bit[n] for n in c.layers) for c in items], dtype=wide)

        i, j = close_pairs(pieces.boxes.bounds(), reach) if items else (np.empty(0, int),) * 2
        a, b = pieces.owner[i], pieces.owner[j]
        keep = a != b
        i, j, a, b = i[keep], j[keep], a[keep], b[keep]
        keep = (mask[a] & mask[b]).astype(bool)
        i, j, a, b = i[keep], j[keep], a[keep], b[keep]
        g = gap(pieces.boxes[i], pieces.boxes[j])
        rows = [(a, b, g.value, g.x, g.y)]
        rows += self._contained(field, mask)
        a, b, value, x, y = (np.concatenate(c) for c in zip(*rows, strict=True))
        a, b = np.minimum(a, b), np.maximum(a, b)
        order = np.lexsort((value, b, a))
        a, b, value, x, y = (t[order] for t in (a, b, value, x, y))
        first = np.ones(len(a), bool)
        first[1:] = (a[1:] != a[:-1]) | (b[1:] != b[:-1])
        keep = first & (value <= reach)
        self.a, self.b, self.value, self.x, self.y = (t[keep] for t in (a, b, value, x, y))
        self.same = (self.net[self.a] == self.net[self.b]) & (self.net[self.a] != self.blank)

    @staticmethod
    def _contained(field: BoardField, mask):
        """Shapes wholly inside a polygon never come near its edges, so test them directly."""
        probes = field.pieces.probes
        boxes, owner = field.pieces.boxes[probes], field.pieces.owner[probes]
        for k, poly in field.pieces.polygons:
            x0, y0, x1, y1 = poly.bounds()
            near = (boxes.x >= x0) & (boxes.x <= x1) & (boxes.y >= y0) & (boxes.y <= y1)
            near &= (owner != k) & (mask[owner] & mask[k]).astype(bool)
            at = np.nonzero(near)[0]
            at = at[poly.contains(boxes.x[at], boxes.y[at])]
            if len(at):
                x, y = boxes.x[at], boxes.y[at]
                depth = poly.distance(x, y) + boxes[at].distance(x, y)
                yield np.full(len(at), k), owner[at], depth, x, y


def _spacing(field: BoardField, pairs: _Pairs, clearance: float) -> list[Finding]:
    items = field.copper
    limit = clearance - TOLERANCE
    bad = np.nonzero(~pairs.same & (pairs.value < max(limit, 1e-9)))[0]
    kept: dict[tuple, list[tuple[float, float]]] = defaultdict(list)
    findings = []
    for k in bad[np.argsort(pairs.value[bad], kind="stable")]:
        one, two = items[pairs.a[k]], items[pairs.b[k]]
        # A footprint's own drawings, such as an antenna or a net tie, belong with its pads.
        kin = one.pin == two.pin or "drawing" in (one.kind, two.kind)
        if one.ref is not None and one.ref == two.ref and kin:
            continue
        if one.net is None and two.net is None:
            named = one.kind == two.kind == "pad" and one.pin and two.pin
            if not named:
                continue
        value, x, y = float(pairs.value[k]), float(pairs.x[k]), float(pairs.y[k])
        # Arcs and joints break one fault into many segments; report each place once.
        owners = tuple(
            sorted(c.identity if c.kind == "pad" else f"{c.kind} {c.net}" for c in (one, two))
        )
        if any(np.hypot(x - u, y - v) < MERGE_RADIUS for u, v in kept[owners]):
            continue
        kept[owners].append((x, y))
        layers = ", ".join(n for n in one.layers if n in two.layers)
        short = value <= 1e-9
        sure = one.exact and two.exact
        if short:
            title = f"{one.label} touches {two.label}"
            detail = f"Different nets overlap by {-value:.3f} mm at ({x:.3f}, {y:.3f}) on {layers}."
        else:
            title = f"{one.label} is too close to {two.label}"
            detail = (
                f"Gap is {value:.3f} mm at ({x:.3f}, {y:.3f}) on {layers}; "
                f"{clearance:.3f} mm is required."
            )
        if not sure:
            detail += " A pad outline was missing, so its bounding rectangle was used."
        findings.append(
            _finding(
                "frep_short" if short else "frep_clearance",
                Severity.error,
                title,
                detail,
                [_at(one, x, y), _at(two, x, y)],
                [one.identity, two.identity],
                1.0 if sure else 0.6,
            )
        )
    return findings


def _outline(field: BoardField, edge_clearance: float) -> list[Finding]:
    if field.outline is None or not field.copper:
        return []
    pieces, edges = field.pieces, field.outline.edge_boxes
    count = len(field.copper)
    value = np.full(count, np.inf)
    x, y = np.zeros(count), np.zeros(count)
    inside = field.outline.contains(pieces.boxes.x, pieces.boxes.y)
    out = np.nonzero(~inside)[0]
    x[pieces.owner[out]], y[pieces.owner[out]] = pieces.boxes.x[out], pieces.boxes.y[out]
    outside = np.zeros(count, bool)
    outside[pieces.owner[out]] = True
    i, j = close_pairs(pieces.boxes.bounds(), edge_clearance, edges.bounds())
    if len(i):
        g = gap(pieces.boxes[i], edges[j])
        # The smallest gap comes last, so it is the one each item keeps.
        order = np.argsort(-g.value, kind="stable")
        n = pieces.owner[i[order]]
        value[n] = g.value[order]
        near = ~outside[n]
        x[n[near]], y[n[near]] = g.x[order[near]], g.y[order[near]]
    findings = []
    for n in np.nonzero(outside | (value < max(edge_clearance - TOLERANCE, 0)))[0]:
        item = field.copper[n]
        crossing = outside[n] or value[n] < 0
        where = f"({x[n]:.3f}, {y[n]:.3f})"
        if crossing:
            title = f"{item.label} extends outside the board"
            detail = f"Copper crosses or lies beyond the outline at {where}."
        else:
            title = f"{item.label} is too close to the board edge"
            detail = f"Gap is {value[n]:.3f} mm at {where}; {edge_clearance:.3f} mm is required."
        findings.append(
            _finding(
                "frep_outline" if crossing else "frep_edge_clearance",
                Severity.error,
                title,
                detail,
                [_at(item, float(x[n]), float(y[n]))],
                [item.identity],
                1.0 if item.exact else 0.6,
            )
        )
    return findings


def _connections(field: BoardField, pairs: _Pairs) -> list[Finding]:
    items = field.copper
    touching = np.nonzero(pairs.same & (pairs.value <= 1e-6))[0]
    firm = _firm(field, pairs, touching)
    sets, strict = _Sets(len(items)), _Sets(len(items))
    for a, b, good in zip(*(t[touching].tolist() for t in (pairs.a, pairs.b)), firm, strict=True):
        sets.join(a, b)
        if good:
            strict.join(a, b)
    weak: dict[str, list[int]] = defaultdict(list)
    for k in touching[~firm]:
        weak[items[pairs.a[k]].net].append(k)
    members = defaultdict(list)
    for i, item in enumerate(items):
        if item.net:
            members[item.net].append(i)

    findings = []
    for net in sorted(field.nets):
        pads = [i for i in members[net] if items[i].kind == "pad" and items[i].pin]
        islands = _islands(sets, pads)
        poured = False
        if len(islands) > 1 or weak[net]:
            poured = _join_zones(field, net, members[net], (sets, strict))
        left = _islands(sets, pads) if poured else islands
        if weak[net] and len(_islands(strict, pads)) > len(left):
            findings.append(_weak_joint(field, pairs, net, weak[net], strict))
        if len(islands) < 2:
            continue
        where = [_at(items[g[0]], *_middle(items[g[0]])) for g in islands]
        names = "; ".join(
            ", ".join(f"{items[i].ref}.{items[i].pin}" for i in g[:4]) + (" ..." * (len(g) > 4))
            for g in islands[:8]
        )
        if len(left) < 2:
            findings.append(
                _finding(
                    "frep_zone_fill",
                    Severity.info,
                    f"Net {net} is only joined by a copper zone",
                    f"Tracks alone leave {len(islands)} separate groups: {names}. A zone outline "
                    "covers them all, but its filled shape is not known here, so the connection "
                    "is not proven.",
                    where[:20],
                    [net],
                    0.3,
                )
            )
            continue
        findings.append(
            _finding(
                "frep_unconnected",
                Severity.error,
                f"Net {net} is split into {len(left)} unconnected groups",
                f"No track, via, pad or zone fill joins these groups: {names}.",
                [_at(items[g[0]], *_middle(items[g[0]])) for g in left][:20],
                [net],
            )
        )
    return findings


def _firm(field: BoardField, pairs: _Pairs, touching: np.ndarray) -> np.ndarray:
    """Which touching pairs KiCad also joins: a track end or centre of one lies in the other."""
    items, pieces = field.copper, field.pieces
    firm = np.zeros(len(touching), bool)
    if not len(touching):
        return firm
    boxes = np.bincount(pieces.owner, minlength=len(items))
    first = np.zeros(len(items), dtype=int)
    first[pieces.owner[::-1]] = np.arange(len(pieces.owner))[::-1]
    known = np.array([bool(c.anchors) for c in items])
    ends = [c.anchors or ((0.0, 0.0),) for c in items]
    spots = np.array([[*e[0], *e[-1]] for e in ends])
    a, b = pairs.a[touching], pairs.b[touching]
    firm |= ~(known[a] & known[b])
    for one, two in ((a, b), (b, a)):
        simple = boxes[two] == 1
        for k in (0, 2):
            x, y = spots[one, k], spots[one, k + 1]
            hit = pieces.boxes[first[two]].distance(x, y) <= 1e-6
            firm |= simple & hit
        for n in np.nonzero(~simple & ~firm)[0]:
            x, y = spots[one[n], ::2], spots[one[n], 1::2]
            firm[n] = (items[two[n]].node.distance(x, y) <= 1e-6).any()
    return firm


def _weak_joint(field: BoardField, pairs: _Pairs, net: str, weak: list[int], strict: _Sets):
    items = field.copper
    apart = [k for k in weak if strict.find(pairs.a[k]) != strict.find(pairs.b[k])]
    spots = [(items[pairs.a[k]], items[pairs.b[k]], pairs.x[k], pairs.y[k]) for k in apart[:20]]
    where = "; ".join(f"{a.label} and {b.label} at ({x:.3f}, {y:.3f})" for a, b, x, y in spots[:8])
    return _finding(
        "frep_weak_joint",
        Severity.warning,
        f"Net {net} is joined only by overlapping edges",
        f"Copper touches, but no track end or pad centre lies inside the other shape: {where}. "
        "The copper conducts, but KiCad reports the net as unconnected. Move the track end into "
        "the pad.",
        [_at(a if a.kind == "pad" else b, float(x), float(y)) for a, b, x, y in spots],
        [net],
    )


def _islands(sets: _Sets, pads: list[int]) -> list[list[int]]:
    groups = defaultdict(list)
    for i in pads:
        groups[sets.find(i)].append(i)
    return sorted(groups.values(), key=len, reverse=True)


def _middle(item: Copper) -> tuple[float, float]:
    x0, y0, x1, y1 = item.node.bounds()
    return (x0 + x1) / 2, (y0 + y1) / 2


def _join_zones(field: BoardField, net: str, members: list[int], groups: tuple[_Sets, ...]) -> bool:
    """Join copper as if this net's unfilled zones were solid. Returns whether there are any."""
    zones = [z for z in field.zones if z.net == net and not z.filled]
    if not zones or not members:
        return False
    nodes = [field.copper[i].node for i in members]
    pieces = Pieces.of(nodes)
    for zone in zones:
        hit = zone.node.contains(pieces.boxes.x, pieces.boxes.y)
        i, j = close_pairs(pieces.boxes.bounds(), 0.0, zone.node.edge_boxes.bounds())
        crossing = gap(pieces.boxes[i], zone.node.edge_boxes[j]).value <= 0
        hit[i[crossing]] = True
        for layer in zone.layers:
            on = [
                members[k]
                for k in np.unique(pieces.owner[hit])
                if layer in field.copper[members[k]].layers
            ]
            for a, b in itertools.pairwise(on):
                for sets in groups:
                    sets.join(a, b)
    return True
