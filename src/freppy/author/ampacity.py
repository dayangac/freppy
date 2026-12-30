from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from ..checks import values
from ..checks.names import is_ground, supply
from ..machine.current import carries, drill_for, width_for
from ..machine.shapes import Shape
from ..models import Design, Finding, Location, Machine, RouteResult, Severity
from ..route.field import shape_distance
from .copper import INNER, TOUCH, WIRE_LINK
from .currents import load_nets
from .errors import finding
from .plan import Plan
from .pour import Ground, inset
from .raster import SPOKE, STEP, pieces_of, spokes
from .toolkit import Toolkit

# A branch that carries less than this needs no wide track.
LIGHT_AMPS = 0.1
# The longest narrow piece between a small pad and copper of full width.
NECK_MM = 2.0
# Currents that small boards usually see; copper good for the last raises no question.
STEPS = (0.5, 1.0, 2.0, 3.0, 5.0)
# Inner copper is usually half as thick, and no machine file says otherwise.
INNER_PART = 0.5
_SIGNAL = ("input", "tri_state", "open_collector", "no_connect", "free")


def net_amps(plan: Plan, assumed: bool = False) -> dict[str, float]:
    """Highest known current of each net. Ground returns at least the largest of them."""
    found = {n: a.amps for n, a in plan.assumed.items() if assumed and n in plan.nets}
    found |= {n: a for n, a in plan.currents.items() if a > 0 and n in plan.nets}
    back = max(found.values(), default=0)
    grounds = [n for n in plan.nets if is_ground(n)]
    if back and grounds:
        main = max(grounds, key=lambda n: len(plan.nets[n]))
        found[main] = max(back, found.get(main, 0))
    return found


def widths_for(plan: Plan, machine: Machine, assumed: bool = True) -> dict[str, float]:
    """The narrowest track in mm for each net with a known current."""
    return {
        net: math.ceil(max(machine.min_track, width_for(amps, machine.copper_um)) * 100) / 100
        for net, amps in net_amps(plan, assumed).items()
    }


def inner_width(width: float, machine: Machine) -> float:
    """The width of inner copper that carries as much as an outer track of this width."""
    amps = carries(width, machine.copper_um)
    return width_for(amps, machine.copper_um * INNER_PART, outer=False)


def is_light(plan: Plan, net: str, ref: str, pin: str) -> bool:
    """Whether this pin surely draws next to nothing from its net."""
    part = plan.part(ref)
    kind = ref.rstrip("0123456789")
    if kind == "C" and len(part.numbers) == 2:
        return True
    if kind == "R":
        ohms = values.resistance(part.value)
        volts = plan.volts.get(net) or supply(net)[1] or max(plan.volts.values(), default=24)
        return bool(ohms) and volts / ohms <= LIGHT_AMPS
    return part.pin_types.get(pin) in _SIGNAL


def heavy_pins(plan: Plan, net: str) -> list[tuple[str, str]]:
    return [(r, n) for r, n in plan.nets[net] if not is_light(plan, net, r, n)]


def route_wide(
    plan: Plan, placed: Design, machine: Machine, toolkit: Toolkit, skip: set[str], **options
) -> tuple[Design, list[Finding]]:
    """The placed board with the nets that carry a known current routed wide enough.

    Pins that draw next to nothing are left for the ordinary routing, which may use thin tracks.
    """
    widths = {
        n: w for n, w in widths_for(plan, machine).items()
        if n not in skip and w > machine.min_track and len({r for r, _ in heavy_pins(plan, n)}) > 1
    }  # fmt: skip
    if not widths:
        return placed, []
    light = {
        (r, p): f"{n}~{r}.{p}" for n in widths for r, p in plan.nets[n] if is_light(plan, n, r, p)
    }

    gaps = options.get("own_gaps") or {}
    if more := {("", new): gaps[old] for new in light.values() if (old := ("", new.rsplit("~", 1)[0])) in gaps}:
        options = options | {"own_gaps": gaps | more}

    def renamed(item, ref):
        return item.model_copy(update={"net": light.get((ref, item.number), item.net)})

    board = placed.board
    apart = placed.model_copy(
        update={
            "parts": [
                p.model_copy(update={"pins": [renamed(x, p.ref) for x in p.pins]})
                for p in placed.parts
            ],
            "nets": [
                n.model_copy(update={"nodes": [x for x in n.nodes if (x.ref, x.pin) not in light]})
                for n in placed.nets
            ],
            "board": board.model_copy(update={"pads": [renamed(p, p.ref) for p in board.pads]}),
        }
    )
    routed: RouteResult = toolkit.route(
        apart, machine, nets=sorted(widths), widths=widths, **options
    )
    done = routed.design
    known = {p.ref for p in placed.parts}
    links = [p for p in done.parts if p.ref not in known]
    extra = {n.name: [x for x in n.nodes if x.ref not in known] for n in done.nets}
    pads = [*board.pads, *(p for p in done.board.pads if p.ref not in known)]
    return placed.model_copy(
        update={
            "parts": [*placed.parts, *links],
            "nets": [
                n.model_copy(update={"nodes": [*n.nodes, *extra.get(n.name, [])]})
                for n in placed.nets
            ],
            "board": done.board.model_copy(update={"pads": pads}),
        }
    ), [f for f in routed.findings if f.rule == "route.narrow"]


def thin_copper(plan: Plan, design: Design, machine: Machine, toolkit: Toolkit) -> list[Finding]:
    """Nets whose copper cannot carry their known current between the parts that need it."""
    found = []
    amps = net_amps(plan)
    for net, need in sorted(widths_for(plan, machine, assumed=False).items()):
        pins = heavy_pins(plan, net)
        if len({r for r, _ in pins}) < 2:
            continue
        judge = _Net(design, machine, net, toolkit)
        if judge.joins(pins, need):
            continue
        sizes = sorted({t.width for t in design.board.tracks if t.net == net and t.width < need})
        best = next((w for w in reversed(sizes) if judge.joins(pins, w)), 0)
        good = carries(best, machine.copper_um) if best else 0
        has = f"only {best:.2f} mm wide" if best else "not joined by tracks that count"
        found.append(
            finding(
                "author.thin-copper", f"{net} carries {amps[net]:g} A but is {has}",
                f"It needs {need:.2f} mm all the way for a rise of 20 °C (IPC-2221, "
                f"{machine.copper_um:g} um copper)"
                + (f"; {best:.2f} mm is good for {good:.1f} A" if best else "")
                + f". Only the last {NECK_MM:g} mm to a small pad may be narrower.",
                key=net, locations=[Location(ref=r, pin=p, net=net) for r, p in pins][:20],
            )
        )  # fmt: skip
    return found


def unsure_copper(
    plan: Plan, design: Design, machine: Machine, toolkit: Toolkit
) -> list[Finding]:
    """What to tell the user about loads whose current nobody stated: warnings, never errors."""
    known, groups = net_amps(plan), defaultdict(list)
    for net in sorted(load_nets(plan)):
        if net in known and net not in plan.unsaid:
            continue
        pins, judge = heavy_pins(plan, net), _Net(design, machine, net, toolkit)
        taken = plan.assumed.get(net)
        tried = {t.width for t in design.board.tracks if t.net == net}
        tried |= {width_for(a, machine.copper_um) for a in STEPS}
        best = next((w for w in sorted(tried, reverse=True) if judge.joins(pins, w)), 0)
        good = carries(best, machine.copper_um) if best else 0
        if not taken and good >= STEPS[-1] - 1e-6:
            continue
        enough = taken and good >= taken.amps - 0.01
        key = (taken.amps, taken.ref, taken.page, enough) if taken else None
        groups[key, round(best, 2) if not enough else 0].append(net)
    found = []
    for (key, best), nets in groups.items():
        names, good = _listed(nets), carries(best, machine.copper_um) if best else 0
        carry, tracks = ("carries", "its track is") if len(nets) == 1 else ("carry", "their tracks are")
        places = [Location(ref=r, pin=p, net=n) for n in nets for r, p in heavy_pins(plan, n)][:20]
        has = f"{tracks} {best:.2f} mm, good for {good:.1f} A" if best else f"{tracks} not wide throughout"
        if key is None:
            more = next((a for a in STEPS if a >= 1.5 * good), STEPS[-1])
            title = f"Nobody said how much current {names} {carry}; {has}"
            need = "it needs" if len(nets) == 1 else "they need"
            detail = f"For {more:g} A {need} {_mm(more, machine)} mm. " \
                "Say the current in the description, and the build makes the tracks that wide."
        else:
            amps, ref, page, enough = key
            quote = next(plan.assumed[n].quote for n in nets)
            title = f"{names}: {amps:g} A assumed, because nobody said the current"
            detail = f"It is the highest continuous output current of {ref}, datasheet page {page}: " \
                f'"{quote}". '
            detail += (
                f"The tracks are at least {_mm(amps, machine)} mm wide for it." if enough
                else f"That needs {_mm(amps, machine)} mm, but {has}."
            )
        found.append(
            finding(
                "author.unknown-current" if key is None else "author.assumed-current",
                title, detail, Severity.warning, key="-".join(nets), locations=places, is_gap=True,
            )
        )  # fmt: skip
    return found


def _listed(nets: list[str]) -> str:
    return nets[0] if len(nets) == 1 else f"{', '.join(nets[:-1])} and {nets[-1]}"


def _mm(amps: float, machine: Machine) -> str:
    return f"{max(machine.min_track, width_for(amps, machine.copper_um)):.2f}"


class _Net:
    """The copper of one net, joined only where it is wide enough."""

    def __init__(self, design: Design, machine: Machine, net: str, toolkit: Toolkit) -> None:
        self.design, self.machine, self.net = design, machine, net
        shapes, close = toolkit.pairs(design, 0.0)
        self.shapes = {i: s for i, s in enumerate(shapes) if s.net == net and s.kind != "hole"}
        self.close = [
            (a, b) for a, b, gap in close if gap <= TOUCH and a in self.shapes and b in self.shapes
        ]
        self.near = defaultdict(set)
        for a, b in self.close:
            self.near[a].add(b)
            self.near[b].add(a)
        self.ground: Ground | None = None
        self.areas = [z for z in design.board.zones if z.net == net and not z.keepout]
        frame = inset(design.board, machine) if self.areas else None
        if frame:
            names = sorted({n for z in self.areas for n in z.layers})
            self.ground = Ground(design, machine, frame, names)

    def joins(self, pins: list[tuple[str, str]], width: float) -> bool:
        """Whether copper of this width joins every part that has one of these pins."""
        parent: dict = {}

        def find(k):
            while parent.setdefault(k, k) != k:
                k = parent[k]
            return k

        strong = self._strong(width)
        for a, b in self.close:
            if a in strong and b in strong:
                parent[find(a)] = find(b)
        pads: dict[tuple, list[int]] = defaultdict(list)
        for i, s in self.shapes.items():
            if s.kind == "pad":
                pads[s.ref, s.pin].append(i)
        for part in self.design.parts:
            for group in part.joined if part.value == WIRE_LINK else []:
                ends = [i for n in group for i in pads[part.ref, n]]
                for i in ends[1:]:
                    parent[find(i)] = find(ends[0])
        for n, area in enumerate(self.areas):
            for layer in area.layers:
                for i, piece in self._poured(area, layer, width, strong):
                    parent[find(i)] = find((n, layer, piece))
        parts: dict[str, set] = defaultdict(set)
        for ref, pin in pins:
            parts[ref] |= {find(i) for i in pads[ref, pin]}
        common = [r for r in parts.values() if r]
        if len(common) < 2:
            return True
        # Pins of one part are not joined inside it, so all parts must share one piece.
        return bool(set.intersection(*common))

    def _strong(self, width: float) -> set[int]:
        board = self.design.board
        least = width - 1e-6
        strong = {i for i, s in self.shapes.items() if s.kind == "pad"}
        strong |= {i for i, s in self.shapes.items() if s.kind == "track" and 2 * s.radius >= least}
        bore = drill_for(width, self.machine.copper_um) - 1e-6
        vias = {i: s for i, s in self.shapes.items() if s.kind == "via"}
        for i, s in vias.items():
            # Vias side by side share the current.
            group = [v for v in vias.values() if math.dist(v.at, s.at) <= 2]
            if sum(board.vias[v.index].drill for v in group) >= bore:
                strong.add(i)
        for i, s in self.shapes.items():
            if s.kind != "pad":
                continue
            pad = board.pads[s.index]
            thin = min(pad.width, pad.height)
            strong |= self._necks(i, min(width, thin) - 1e-3, width)
        return strong

    def _necks(self, pad: int, thin: float, width: float) -> set[int]:
        """Narrow tracks that lead from this pad to wide copper within the allowed length."""
        found: set[int] = set()
        ends = [(pad, 0.0)]
        while ends:
            at, gone = ends.pop()
            for i in self.near[at]:
                s = self.shapes[i]
                if i in found or s.kind != "track" or not thin <= 2 * s.radius < width - 1e-6:
                    continue
                length = gone + self._outside(s, self.shapes[pad])
                if length <= NECK_MM:
                    found.add(i)
                    ends.append((i, length))
        return found

    @staticmethod
    def _outside(track: Shape, pad: Shape) -> float:
        """How much of the track lies outside the pad."""
        a, b = track.points[0], track.points[-1]
        size = math.dist(a, b)
        t = np.linspace(0, 1, max(2, math.ceil(size / 0.02)))
        x, y = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        return size * float((shape_distance(pad, x, y) > 0).mean())

    def _poured(self, area, layer: str, width: float, strong: set[int]):
        """Which strong copper reaches which part of an area that is `width` wide throughout."""
        ground = self.ground
        if ground is None or layer not in area.layers:
            return
        grid = ground.grid
        if layer in INNER:
            width = inner_width(width, self.machine)
        if loops := area.filled.get(layer, []):
            field = grid.far()
            for loop in loops:
                grid.draw(field, Shape("fill", None, tuple(loop), 0.0, frozenset()), STEP)
            free = field <= 0
        else:
            x, y = np.meshgrid(grid.xs, grid.ys)
            whole = Shape("fill", None, tuple(area.polygon), 0.0, frozenset())
            free = ground.free(layer, self.net, area.solid) & (shape_distance(whole, x, y) <= 0)
        core = _eroded(free, width / 2)
        pieces = pieces_of(core)
        near = width / 2 + 2 * STEP
        for i in strong:
            s = self.shapes[i]
            if layer not in s.layers:
                continue
            if s.kind == "pad" and not area.solid:
                count: dict[int, int] = defaultdict(int)
                for turn in ground.turns(s):
                    here = _spoke_pieces(ground, free, pieces, s, turn, near)
                    for n in here:
                        count[n] = max(count[n], here.count(n))
                yield from ((i, n) for n, k in count.items() if k * SPOKE >= width - 1e-6)
                continue
            field = grid.far()
            grid.draw(field, s, near)
            yield from ((i, int(n)) for n in np.unique(pieces[(field <= near) & core]))


def _spoke_pieces(ground: Ground, free, pieces, shape: Shape, turn: float, near: float) -> list[int]:
    """The wide piece that each thermal spoke of a pad ends at."""
    grid, found = ground.grid, []
    marks = np.arange(1, free.size + 1).reshape(free.shape)
    for spot in spokes(grid, np.where(free, marks, 0), shape, turn):
        j, i = divmod(spot - 1, free.shape[1])
        k = math.ceil(near / STEP)
        part = pieces[max(0, j - k): j + k + 1, max(0, i - k): i + k + 1]
        if part.any():
            found.append(int(part[part > 0][0]))
    return found


def _eroded(free: np.ndarray, radius: float) -> np.ndarray:
    """Cells whose whole surroundings out to `radius` are free."""
    k = math.ceil(radius / STEP - 1e-6)
    h, w = free.shape
    wide = np.zeros((h + 2 * k, w + 2 * k), bool)
    wide[k: k + h, k: k + w] = free
    core = free.copy()
    for dy in range(-k, k + 1):
        for dx in range(-k, k + 1):
            if math.hypot(dx, dy) <= k + 1e-6:
                core &= wide[k + dy: k + dy + h, k + dx: k + dx + w]
    return core


