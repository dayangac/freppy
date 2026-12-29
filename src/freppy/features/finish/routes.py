from __future__ import annotations

import heapq
import itertools
import math
import time
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from functools import cached_property
from itertools import combinations

import numpy as np

from ...machine.shapes import (
    Shape,
    board_shapes,
    bores,
    close_pairs,
    copper_layers,
    drawings,
    fills,
    outline_edges,
    segment_distance,
    ties,
)
from ...models import Board, Design, Machine, Track, Via, Zone
from ...route import route
from ...route.field import shape_distance
from .joined import Link, joined, open_links
from .probe import SAG, Probe, Way, closest, merged
from .rules import BoardRules, NetRule

SECONDS = 180
_ROUND = 16


@dataclass
class Routed:
    """The board with the new copper, and the connections that are still open."""

    design: Design
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    left: list[Link] = field(default_factory=list)
    narrow: list[str] = field(default_factory=list)
    seconds: float = 0
    late: bool = False


@dataclass
class Loose:
    """Two parts of a net that do not touch: `piece`, and all or some of the rest."""

    net: str
    piece: list[Shape]
    rest: list[Shape]

    @cached_property
    def ends(self) -> list[Shape]:
        return closest(self.piece, self.rest)

    @property
    def at(self) -> tuple[float, float]:
        return self.ends[0].at

    @property
    def gap(self) -> float:
        return math.dist(self.ends[0].at, self.ends[1].at)


def net_pieces(design: Design, nets: Collection[str] | None = None) -> dict[str, list[list[Shape]]]:
    """The copper of each net in connected pieces, without copper areas that reach nothing."""
    own: dict[str, list[Shape]] = defaultdict(list)
    for s in board_shapes(design) + drawings(design) + fills(design.board):
        if s.net and s.kind != "hole" and (nets is None or s.net in nets):
            own[s.net].append(s)
    tied, found = ties(design), {}
    for net, shapes in sorted(own.items()):
        by_group: dict[int, list[Shape]] = defaultdict(list)
        for s, g in zip(shapes, joined(shapes, tied), strict=True):
            by_group[g].append(s)
        found[net] = [
            p for p in by_group.values() if any(s.kind in ("pad", "track", "via") for s in p)
        ]
    return found


def loose_pieces(design: Design, nets: Collection[str] | None = None) -> list[Loose]:
    """Copper that hangs on nothing. KiCad counts each such piece as an open connection too."""
    found = []
    for net, pieces in net_pieces(design, nets).items():
        bare = [p for p in pieces if not any(s.kind == "pad" for s in p)]
        if len(bare) == len(pieces):
            bare = bare[1:]
        for piece in bare:
            rest = [s for p in pieces if p is not piece for s in p]
            found.append(Loose(net, piece, rest))
    return found


def usual_width(design: Design, net: str, rule: NetRule) -> float:
    """The width that most of this net's copper has already, or what its class asks for."""
    lengths: Counter[float] = Counter()
    for t in design.board.tracks:
        if t.net == net:
            lengths[round(t.width, 4)] += math.dist((t.x1, t.y1), (t.x2, t.y2))
    return max(rule.width, max(lengths, key=lambda w: (lengths[w], w)) if lengths else 0)


def _grown(shape: Shape, by: float) -> list[tuple[float, float]]:
    """A polygon that surely covers the shape grown by a distance."""
    reach = (shape.radius + by) / math.cos(math.pi / _ROUND)
    points = [
        (x + reach * math.cos(2 * math.pi * k / _ROUND), y + reach * math.sin(2 * math.pi * k / _ROUND))
        for x, y in shape.points
        for k in range(_ROUND)
    ]  # fmt: skip
    points = sorted(set(points))

    def half(row):
        out: list[tuple[float, float]] = []
        for p in row:
            while len(out) > 1 and (
                (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])
            ) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(points) + half(points[::-1])


def _fences(design: Design, rules: BoardRules, gap: float, nets: Collection[str]) -> list[Zone]:
    """Areas around the copper of nets that ask for more room than the router is told."""
    wide = {
        n: c for n in {s.net for s in board_shapes(design)} - set(nets)
        if n and (c := rules.of(n).clearance) > gap + 1e-6
    }  # fmt: skip
    if not wide:
        return []
    return [
        Zone(layers=sorted(s.layers), polygon=_grown(s, wide[s.net]), keepout=True)
        for s in board_shapes(design) + drawings(design)
        if s.net in wide and s.layers
    ]


def in_no_via(rules: BoardRules, via: Shape) -> bool:
    """Whether a via reaches into an area that forbids vias."""
    x, y = (np.array([v]) for v in via.at)
    return any(
        area.layers & set(via.layers) and shape_distance(area, x, y)[0] < via.radius - 1e-4
        for area in rules.no_vias
    )


def crowded(
    design: Design, rules: BoardRules, tracks: int, vias: int, against: tuple[int, int] | None = None
) -> set[str]:
    """Nets with new copper that breaks a rule of the board: distances, holes, edge, areas.

    New is what comes after these counts. With `against`, it names the nets on the other side whose
    copper comes after those counts.
    """
    start = against or (tracks, vias)
    since = {"track": start[0], "via": start[1]}

    def new(s: Shape) -> bool:
        if s.kind == "hole":
            return s.ref is None and s.net is not None and s.index >= vias
        return s.kind == "track" and s.index >= tracks or s.kind == "via" and s.index >= vias

    shapes = [*board_shapes(design), *drawings(design), *bores(design), *rules.avoid]
    fresh = [s for s in shapes if new(s)]
    if not fresh:
        return set()
    most = max(max(rules.of(n).clearance for n in {s.net for s in shapes}),
               rules.hole_to_hole, rules.hole_gap, *rules.own_gaps.values())  # fmt: skip
    boxes, mine = (np.array([s.box for s in x]) for x in (shapes, fresh))
    near = np.zeros(len(shapes), bool)
    for x0, y0, x1, y1 in mine:
        near |= ((boxes[:, 0] < x1 + most) & (boxes[:, 2] > x0 - most)
                 & (boxes[:, 1] < y1 + most) & (boxes[:, 3] > y0 - most))  # fmt: skip
    shapes = [s for s, n in zip(shapes, near, strict=True) if n]

    def need(a: Shape, b: Shape) -> float:
        bored = [s.kind == "hole" for s in (a, b)]
        if all(bored):
            return rules.hole_to_hole
        if a.net == b.net:
            return -math.inf
        if "keepout" in (a.kind, b.kind):
            return 0.0
        if any(bored):
            hole = a if bored[0] else b
            return max(rules.hole_gap, 0 if hole.net else rules.gap(a.net, b.net))
        return max(rules.around(a, b.net), rules.around(b, a.net))

    pairs = close_pairs(shapes, most - 1e-4, lambda a, b: new(a) or new(b))
    bad = {
        s.net
        for i, j, d in pairs
        if d < need(shapes[i], shapes[j]) - 1e-4
        for s in (shapes[i], shapes[j])
        if s.net and s.index >= since.get("via" if s.kind == "hole" else s.kind, math.inf)
        and not (s.kind == "hole" and s.ref)
    }  # fmt: skip
    if against:
        return bad
    edges = outline_edges(design.board)
    for s in fresh:
        if s.kind == "hole" or s.net in bad:
            continue
        ends = np.array([(*s.points[0], *s.points[-1])])
        far = segment_distance(np.repeat(ends, len(edges), 0), edges) if len(edges) else []
        over = len(far) and far.min() < s.radius + rules.edge - 1e-4
        if over or s.kind == "via" and in_no_via(rules, s):
            bad.add(s.net)
    return bad


def _told(design: Design, rules: BoardRules, gap: float, nets: Collection[str]) -> Design:
    """The board as the router has to see it."""
    board = design.board
    seen = {"zones": [*board.zones, *_fences(design, rules, gap, nets)]}
    if rules.side:
        shut = set(copper_layers(board)) - {rules.side}
        seen["layers"] = [n for n in board.layers if n not in shut]
    return design.model_copy(update={"board": board.model_copy(update=seen)})


def _with_new(design: Design, made: Board) -> Design:
    """Only the new copper is taken over, so nothing the router did can touch the rest."""
    board, through = design.board, copper_layers(design.board)
    new = {
        "tracks": [*board.tracks, *made.tracks[len(board.tracks) :]],
        # The patch writer compares vias by every layer they pass.
        "vias": [
            *board.vias,
            *(v.model_copy(update={"layers": through}) for v in made.vias[len(board.vias) :]),
        ],
    }
    return design.model_copy(update={"board": board.model_copy(update=new)})


def _without(design: Design, nets: Collection[str], tracks: int, vias: int) -> Design:
    """Take back the new copper of some nets."""
    board = design.board
    kept = {
        "tracks": [t for i, t in enumerate(board.tracks) if i < tracks or t.net not in nets],
        "vias": [v for i, v in enumerate(board.vias) if i < vias or v.net not in nets],
    }
    return design.model_copy(update={"board": board.model_copy(update=kept)})


class _Job:
    def __init__(self, design: Design, rules: BoardRules, seed: int, seconds: float,
                 thinnest: float | None) -> None:  # fmt: skip
        self.base, self.rules, self.seed = design, rules, seed
        self.old = len(design.board.tracks), len(design.board.vias)
        self.until = time.monotonic() + seconds
        self.narrow: set[str] = set()
        self.late = False
        narrow = min((t.width for t in design.board.tracks if t.width > 0), default=math.inf)
        self.floor = max(rules.width, 0.05), min(narrow, thinnest or math.inf)

    def plan(self, net: str, tight: bool) -> tuple[float, float, float, float]:
        """Gap, track width, via size and drill for one net."""
        rule = self.rules.of(net)
        width = usual_width(self.base, net, rule)
        if not tight:
            return rule.clearance, width, rule.via, rule.drill
        # A smaller via than the class names is legal down to the board's own limit.
        least = max(self.floor[0], min(width, self.floor[1], rule.width))
        return rule.clearance, least, self.rules.via, self.rules.drill

    def lay(self, design: Design, nets: Collection[str], tight: bool) -> Design:
        """One pass over the open nets, those that need the most room first."""
        groups: dict[tuple, dict[str, float]] = defaultdict(dict)
        for net in nets:
            gap, width, via, drill = self.plan(net, tight)
            groups[gap, via, drill][net] = width
        for (gap, via, drill), widths in sorted(groups.items(), key=lambda g: g[0], reverse=True):
            machine = self.rules.machine(gap, min(widths.values()), via, drill)
            design = self.one(design, machine, widths)
        return design

    def one(self, design: Design, machine: Machine, widths: dict[str, float]) -> Design:
        left = self.until - time.monotonic()
        if left < 1:
            self.late = True
            return design
        board = design.board
        done = route(
            _told(design, self.rules, machine.min_gap, widths), machine, seed=self.seed, timeout=min(left, 90), nets=set(widths), widths=widths,
            own_gaps=self.rules.own_gaps,
        )
        self.late = self.late or any(f.rule == "route.timeout" for f in done.findings)
        self.narrow |= {
            f.locations[0].net for f in done.findings if f.rule == "route.narrow" and f.locations
        }
        design = _with_new(design, done.design.board)
        old = len(board.tracks), len(board.vias)
        while bad := crowded(design, self.rules, *old):
            design = _without(design, bad, *old)
        return design


def _strong_pieces(design: Design, rules: BoardRules, net: str) -> list[tuple[bool, list[Shape]]]:
    """The pieces of a net, each with whether a pin with the known current is on it."""
    pins = set(rules.strong[net].pins)
    return [
        (any(s.kind == "pad" and (s.ref, s.pin) in pins for s in piece), piece)
        for piece in net_pieces(design, [net]).get(net, [])
    ]


def lacks_strong(design: Design, rules: BoardRules, net: str) -> bool:
    """Whether pins that carry the known current of this net are still apart."""
    return net in rules.strong and sum(s for s, _ in _strong_pieces(design, rules, net)) > 1


def _lay_strong(design: Design, job: _Job, nets: Collection[str]) -> tuple[Design, set[str]]:
    """Join the pins that carry a known current. Also names the nets that have no room for it."""
    failed = set()
    rules = job.rules
    for net in sorted(nets & rules.strong.keys(), key=lambda n: (-rules.strong[n].width, n)):
        pieces = _strong_pieces(design, rules, net)
        if sum(strong for strong, _ in pieces) < 2:
            continue
        # Pieces that carry next to nothing get names of their own; thin tracks reach them later.
        alias = {
            (s.kind, s.index): f"{net}~{k}"
            for k, (strong, piece) in enumerate(pieces) if not strong for s in piece
        }  # fmt: skip
        board = design.board
        named = {
            f"{kind}s": [
                x.model_copy(update={"net": alias[kind, i]}) if (kind, i) in alias else x
                for i, x in enumerate(items)
            ]
            for kind, items in (("pad", board.pads), ("track", board.tracks), ("via", board.vias))
        }
        apart = design.model_copy(update={"board": board.model_copy(update=named)})
        rule, width = rules.of(net), rules.strong[net].width
        machine = rules.machine(rule.clearance, rule.width, rule.via, rule.drill)
        old = len(board.tracks), len(board.vias)
        done = route(
            _told(apart, rules, machine.min_gap, [net]), machine, seed=job.seed, nets={net},
            widths={net: width}, timeout=max(1, min(job.until - time.monotonic(), 90)),
            own_gaps=rules.own_gaps,
        )  # fmt: skip
        trial = _with_new(design, done.design.board)
        if (
            any(f.rule == "route.narrow" for f in done.findings)
            or lacks_strong(trial, rules, net)
            or crowded(trial, rules, *old)
        ):
            failed.add(net)
        else:
            design = _needed(trial, net, old)
    return design, failed


def _needed(design: Design, net: str, old: tuple[int, int]) -> Design:
    """Without the new tracks that join nothing, such as a neck at a pad that needed none."""
    count = len(net_pieces(design, [net])[net])
    fresh = design.board.tracks[old[0] :]
    for t in sorted(fresh, key=lambda t: t.width):
        tracks = [x for x in design.board.tracks if x is not t]
        less = design.model_copy(update={"board": design.board.model_copy(update={"tracks": tracks})})
        if len(net_pieces(less, [net])[net]) <= count:
            design = less
    return design


def _score(design: Design, nets: Collection[str], old: tuple[int, int]) -> tuple[int, float]:
    board = design.board
    return len(open_links(design, nets)), _cost(board.tracks[old[0] :], board.vias[old[1] :])


def _cost(tracks: list[Track], vias: list[Via]) -> float:
    """Length in mm, where a via counts as much as 5 mm."""
    return sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in tracks) + 5 * len(vias)


# Margin around the two pads and grid step of each try, in mm. The first is fine and near.
_TRIES = ((3.0, 0.025), (6.0, 0.05), (20.0, 0.1))
_NEAR_TRIES = ((1.5, 0.05), (4.0, 0.05))
# Gaps up to this many mm are bridged one by one.
NEAR = 12.0
MANY_PIECES = 60


def thread(
    design: Design, rules: BoardRules, link: Link | Loose, width: float, via: float, drill: float,
    tries: tuple[tuple[float, float], ...] = _TRIES, longest: float = math.inf,
) -> Design | None:
    """The board with this one connection laid on a fine grid, or None if there is no free way."""
    old = len(design.board.tracks), len(design.board.vias)
    sides = (link.piece, link.rest) if isinstance(link, Loose) else None
    link = (link.net,) if isinstance(link, Loose) else link

    def count(at: Design) -> int:
        return len(net_pieces(at, [link[0]])[link[0]])

    before = count(design)
    for margin, step in tries:
        for align in (0, 1):
            for sag in (0.0, SAG):
                probe = Probe(
                    design, rules, link, width, via, drill,
                    margin=margin, step=step, align=align, sag=sag, sides=sides,
                )  # fmt: skip
                ways = [
                    probe.way(path, layers)
                    for layers in probe.sets
                    if (path := probe.search(layers=layers)) is not None
                ]
                if not ways:
                    break
                way = min(ways, key=lambda w: _cost(w.tracks, w.vias))
                if _cost(way.tracks, way.vias) > longest:
                    break
                trial = merged(design, way)
                if not crowded(trial, rules, *old) and count(trial) < before:
                    return trial
    return None


def _bridge(design: Design, job: _Job, nets: Collection[str]) -> Design:
    """Close the short gaps first, each on the nearest way, before anything takes their room."""
    waiting: list[tuple[float, int, Loose]] = []
    count = itertools.count()

    def queue(net: str) -> None:
        pieces = net_pieces(design, [net]).get(net, [])
        if len(pieces) > MANY_PIECES:
            return
        for a, b in combinations(pieces, 2):
            if (one := Loose(net, a, b)).gap <= NEAR:
                heapq.heappush(waiting, (one.gap, next(count), one))

    for net in sorted(nets):
        queue(net)
    half = time.monotonic() + (job.until - time.monotonic()) * 0.4
    tried: set[tuple] = set()
    while waiting and time.monotonic() < half:
        _, _, one = heapq.heappop(waiting)
        name = one.net, *sorted(e.at for e in one.ends)
        if name in tried:
            continue
        tried.add(name)
        _, width, via, drill = job.plan(one.net, False)
        if laid := thread(design, job.rules, one, width, via, drill, _NEAR_TRIES,
                          2 * one.gap + 3):
            design = laid
            waiting = [w for w in waiting if w[2].net != one.net]
            heapq.heapify(waiting)
            queue(one.net)
    return design


def _thread(design: Design, job: _Job, wanted: Collection[str]) -> Design:
    """Try each connection that is still open on a finer grid, where the router's is too coarse."""
    for link in open_links(design, wanted):
        for tight in (False, True):
            if time.monotonic() > job.until:
                job.late = True
                return design
            _, width, via, drill = job.plan(link[0], tight)
            if laid := thread(design, job.rules, link, width, via, drill):
                design = laid
                break
    return design


def _gather(design: Design, job: _Job, nets: Collection[str]) -> Design:
    """Join the loose pieces, once every connection between pads has had its turn."""
    skip: set[tuple[float, float]] = set()
    while time.monotonic() < job.until:
        one = next((x for x in loose_pieces(design, nets) if x.at not in skip), None)
        if one is None:
            break
        skip.add(one.at)
        for tight in (False, True):
            _, width, via, drill = job.plan(one.net, tight)
            if laid := thread(design, job.rules, one, width, via, drill):
                design = laid
                break
    return design


def _swap(design: Design, job: _Job, wanted: Collection[str]) -> Design:
    """Where our own new copper shuts a connection in, lay that one first and the others again."""
    tried = set()
    while time.monotonic() < job.until:
        links = open_links(design, wanted)
        link = next((x for x in links if _name(x) not in tried), None)
        if link is None:
            break
        tried.add(_name(link))
        for tight in (False, True):
            _, width, via, drill = job.plan(link[0], tight)
            others = {t.net for t in design.board.tracks[job.old[0] :]} - {link[0]}
            alone = _without(design, others, *job.old)
            first = thread(alone, job.rules, link, width, via, drill)
            if first is None:
                continue
            old = len(alone.board.tracks), len(alone.board.vias)
            own = Way(first.board.tracks[old[0] :], first.board.vias[old[1] :])
            both = merged(design, own)
            count = len(design.board.tracks), len(design.board.vias)
            nets = crowded(both, job.rules, *count, against=job.old) - {link[0]}
            first = merged(_without(design, nets, *job.old), own)
            trial = _thread(job.lay(first, nets, False), job, nets | {link[0]})
            if len(open_links(trial, wanted)) < len(links):
                design = trial
                break
    return design


def _name(link: Link) -> tuple[str, ...]:
    net, a, b = link
    return net, a.ref, a.pin, b.ref, b.pin


def route_rest(
    design: Design,
    rules: BoardRules,
    nets: Collection[str] | None = None,
    *,
    seed: int = 0,
    seconds: float = SECONDS,
    thinnest: float | None = None,
) -> Routed:
    """Route the open connections and leave all copper that is there as it is."""
    began = time.monotonic()
    wanted = {net for net, *_ in open_links(design, nets)}
    astray = {x.net for x in loose_pieces(design, nets)}
    if not wanted | astray:
        return Routed(design)
    job = _Job(design, rules, seed, seconds, thinnest)
    first, asked = job.old, wanted
    design, failed = _lay_strong(design, job, wanted | astray)
    # Wide copper counts as there from the start, so nothing lays it again and thinner.
    job.old = len(design.board.tracks), len(design.board.vias)
    wanted, astray = wanted - failed, astray - failed

    def still(at: Design) -> set[str]:
        return {net for net, *_ in open_links(at, wanted)}

    near = _bridge(design, job, wanted | astray)
    done = near
    if short := still(done):
        done = job.lay(done, short, False)
    if short := still(done):
        done = job.lay(done, short, True)
    best = _score(done, wanted, job.old), done
    # The nets that found no way go first in another try from the start.
    for tight in (False, True):
        short = still(best[1])
        if not short or time.monotonic() > job.until - 5:
            break
        trial = job.lay(design, short, tight)
        trial = job.lay(_bridge(trial, job, wanted | astray), wanted - short, tight)
        if again := still(trial):
            trial = job.lay(trial, again, True)
        if (score := _score(trial, wanted, job.old)) < best[0]:
            best = score, trial
    result = _swap(_thread(best[1], job, wanted), job, wanted)
    result = _gather(result, job, wanted | astray)
    return Routed(
        design=result,
        tracks=result.board.tracks[first[0] :],
        vias=result.board.vias[first[1] :],
        left=open_links(result, asked),
        narrow=sorted(job.narrow),
        seconds=round(time.monotonic() - began, 2),
        late=job.late,
    )
