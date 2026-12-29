from __future__ import annotations

import copy
import itertools
import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from ...models import Part
from . import groups
from .canvas import HALF, SIZE, Canvas, Point, _span
from .circuit import Block, Chain, Circuit, natural
from .shapes import (
    DOWN,
    LEFT,
    RIGHT,
    UP,
    Box,
    Dir,
    Group,
    Label,
    Placed,
    Port,
    Spot,
    Text,
    Wire,
    snap,
    text_width,
    union,
)  # fmt: skip

WIRE_LIMIT = 60.0
TRIES = 7
LONG_ROW = 10
LONE = 36.0


class NoRoom(ValueError):
    pass


@dataclass
class Picture:
    """One finished block, in its own coordinates."""

    title: str
    symbols: list[Placed] = field(default_factory=list)
    wires: list[Wire] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    dots: list[tuple[Point, str]] = field(default_factory=list)
    open_pins: list[Point] = field(default_factory=list)

    def extent(self) -> Box:
        found = [b for s in self.symbols for b in s.boxes()]
        found += [w.box for w in self.wires] + [x.box for x in self.labels]
        return union(found) if found else (0, 0, 4, 4)


class Painter:
    """Draws one block: the main symbol first, then each helper where its wires are shortest."""

    def __init__(
        self, circuit: Circuit, block: Block, wide: set[str], faces_right: bool, plain: bool = False
    ) -> None:
        self.circuit = circuit
        self.block = block
        self.wide = wide
        self.faces_right = faces_right
        # Everything by labels: never pretty, but it always finds room.
        self.plain = plain
        self.canvas = Canvas()
        self.symbols: list[Placed] = []
        self.labels: list[Label] = []
        self.open_pins: list[Point] = []
        # Pins that still need a wire, a label or a power symbol.
        self.todo: list[tuple[Spot, str]] = []
        self.named: set[Point] = set()
        # Vertical supply lines beside the main symbol, counted per side.
        self.columns: dict[Dir, int] = {}

    # The parts of the picture

    def _pending(self) -> dict[str, int]:
        """How many ports of parts that are not drawn yet are on each net."""
        found: dict[str, int] = defaultdict(int)
        for options in self.waiting:
            for port in options[0].ports:
                found[port.net] += 1
        return found

    def run(self) -> Picture:
        block, circuit = self.block, self.circuit
        rails, others = [], []
        for chain in block.chains:
            taps = [k for k in chain.links if k.taps]
            inner = [n for n in chain.nets[1:-1] if len(circuit.users[n]) > 2]
            ends = [circuit.is_rail(chain.nets[0]), circuit.is_rail(chain.nets[-1])]
            (rails if all(ends) and not taps and not inner else others).append(chain)
        self.waiting: list[list[Group]] = []
        main, more, supplies = self._anchors()
        for part, caps in block.crystals:
            self.waiting.append([groups.crystal(circuit, part, caps, d) for d in (RIGHT, LEFT)])
        self.waiting += [self._chain_options(c) for c in others]
        self.waiting += more
        banks = self._banks(rails, supplies)
        if main is None:
            main = self.waiting.pop(0)[0] if self.waiting else banks.pop(0) if banks else None
        if block.loose:
            self._stack()
        elif main is not None:
            self._put(main)
        self._buses()
        self._dress()
        self._rails_first()
        self._grow()
        self._join_rest()
        for group in banks:
            self._put(self._loose([group]))
        if block.flags:
            self._put(self._loose([groups.flags_group(circuit, block.flags)]))
        self._name_all()
        return self._picture()

    def _anchors(self) -> tuple[Group | None, list[list[Group]], list[tuple]]:
        circuit = self.circuit
        found: list[tuple[Part, int]] = []
        supplies = []
        for part in self.block.anchors:
            units = list(circuit.drawings[part.ref].units)
            if own := circuit.power_unit(part.ref):
                units.remove(own[0])
                supplies.append((part, *own))
            found += [(part, u) for u in sorted(units, key=lambda u: (self._idle(part, u), u))]
        if not found:
            return None, [], supplies
        part, unit = found[0]
        mirror = False
        if circuit.is_connector(part):
            outs = [p.out for p in Placed(circuit.drawings[part.ref], unit, part).pins()]
            if len(set(outs)) == 1 and outs[0][0]:
                mirror = (outs[0] == RIGHT) != self.faces_right
        rest = []
        for p, u in found[1:]:
            options = [groups.single(circuit, p, u)]
            spots = options[0].symbols[0].pins()
            if (circuit.is_connector(p) or circuit.is_transistor(p) or len(spots) == 1) and spots:
                options.append(groups.single(circuit, p, u, mirror=True))
            rest.append(options)
        return groups.single(circuit, part, unit, mirror), rest, supplies

    def _idle(self, part: Part, unit: int) -> bool:
        """A unit that is only tied off, such as the spare half of an op-amp."""
        for lead in self.circuit.drawings[part.ref].units[unit].leads:
            pin = part.pin(lead.number)
            if not pin or not pin.net or self.circuit.is_rail(pin.net):
                continue
            if any(r != part.ref for r, _ in self.circuit.users[pin.net]):
                return False
        return True

    def _chain_options(self, chain: Chain) -> list[Group]:
        circuit = self.circuit
        rail = [circuit.is_rail(n) for n in (chain.nets[0], chain.nets[-1])]
        sides = [groups.column(circuit, chain, s) for s in ("right", "left")]
        if any(k.taps for k in chain.links):
            sides = [sides[0], _mirrored(sides[0])]
        if any(rail):
            return sides
        turns = [groups.row(circuit, chain), groups.row(circuit, chain.flipped())]
        return [*turns, *sides, groups.column(circuit, chain.flipped())]

    def _banks(self, chains: list[Chain], supplies: list[tuple]) -> list[Group]:
        same: dict[tuple[str, str], list[Group]] = defaultdict(list)
        for part, unit, top, bottom in supplies:
            same[top, bottom].append(groups.supply_unit(self.circuit, part, unit, top, bottom))
        for chain in sorted(chains, key=lambda c: natural(c.refs[0])):
            same[chain.nets[0], chain.nets[-1]].append(groups.column(self.circuit, chain))
        return [
            groups.bank(self.circuit, *key, row[i : i + 8])
            for key, row in sorted(same.items()) for i in range(0, len(row), 8)
        ]  # fmt: skip

    # Putting groups down

    def _put(self, group: Group) -> None:
        self.canvas.add(group)
        self.symbols += group.symbols
        self.labels += group.labels
        for label in group.labels:
            self.named.add((label.x, label.y))
        for symbol in group.symbols:
            for spot in symbol.pins():
                if symbol.part is None:
                    self.canvas.pin((spot.x, spot.y), symbol.net)
                    self.named.add((spot.x, spot.y))
                    continue
                pin = symbol.part.pin(spot.number)
                net = pin.net if pin else None
                if net is None:
                    at = (spot.x, spot.y)
                    self.canvas.pin(at, f"open {symbol.part.ref}.{spot.number}")
                    self.canvas.block((at[0] - 0.4, at[1] - 0.4, at[0] + 0.4, at[1] + 0.4))
                    if at not in self.open_pins:
                        self.open_pins.append(at)
                    continue
                if (
                    not self.canvas.arms((spot.x, spot.y))
                    and (spot.x, spot.y) not in self.canvas.pins
                ):
                    self.canvas.pin(spot, net)
                    if group.kind == "symbol":
                        self.todo.append((spot, net))
                else:
                    self.canvas.pin((spot.x, spot.y), net)

    def _stack(self) -> None:
        """Parts without pins, below each other."""
        x = wide = 0
        for i, part in enumerate(self.block.loose):
            if i and i % 6 == 0:
                x, wide = x + wide + 3, 0
            unit = next(iter(self.circuit.drawings[part.ref].units))
            group = groups.single(self.circuit, part, unit)
            a, b, c, _ = group.extent()
            high = 8 if len(self.block.loose) < 7 else 7
            self._put(group.moved(snap(x - a), snap(i % 6 * high - b)))
            wide = max(wide, snap(c - a))

    def _buses(self) -> None:
        """Three or more pins of one rail on a side hang on one line with one symbol."""
        for out in (LEFT, RIGHT):
            here = [(s, n) for s, n in self.todo if s.out == out]
            if len({s.x for s, _ in here}) != 1:
                continue
            rows = [s.y for s, _ in here]
            nets: dict[str, list[Spot]] = defaultdict(list)
            for spot, net in here:
                if self.circuit.is_rail(net):
                    nets[net].append(spot)
            for net in sorted(nets, key=lambda n: (self.circuit.level[n], n)):
                pins = sorted(nets[net], key=lambda s: s.y)
                # Neighbours need no line of their own.
                if len(pins) < 3 or pins[-1].y - pins[0].y <= 2 * len(pins) - 2:
                    continue
                self.columns[out] = self.columns.get(out, 0) + 1
                x = pins[0].x + out[0] * self.columns[out]
                up = self.circuit.level[net] == 1
                end = min(rows) - 2 if up else max(rows) + 2
                stops = sorted({s.y for s in pins} | {end})
                group = Group([groups.power(self.circuit, net, x, end)])
                group.wires = [Wire(net, s.x, s.y, x, s.y) for s in pins]
                group.wires += [Wire(net, x, a, x, b) for a, b in itertools.pairwise(stops)]
                self._put(group)
                self.canvas.served({(s.x, s.y) for s in pins})

    def _dress(self) -> None:
        """Give the pins that need nothing else their label or power symbol at once."""
        pending = self._pending()
        here: dict[str, int] = defaultdict(int)
        for _, net in self.todo:
            here[net] += 1
        rest = []
        upright: dict[tuple[str, Dir, int], list[Spot]] = defaultdict(list)
        for spot, net in self.todo:
            if self.canvas.arms((spot.x, spot.y)):
                continue
            if self.circuit.is_rail(net):
                level = self.circuit.level[net]
                if spot.out == (UP if level == 1 else DOWN):
                    upright[net, spot.out, spot.y].append(spot)
                else:
                    rest.append((spot, net))
            elif (
                self.plain
                or not pending[net]
                and (here[net] == 1 or not spot.out[0])
                and net in self.wide
            ):
                if not self._flag_at(spot, net):
                    rest.append((spot, net))
            else:
                rest.append((spot, net))
        for (net, out, _), spots in sorted(upright.items(), key=lambda i: (i[0][0], i[0][2])):
            rest += [(s, net) for s in self._rail_pins(net, out, spots)]
        self.todo = [t for t in rest if not self._straight(*t, pending, here)]

    def _straight(self, spot: Spot, net: str, pending: dict[str, int], here: dict) -> bool:
        """On a long row of pins a name goes straight out, before supplies take its place."""
        if self.plain or not spot.out[0] or self.circuit.is_rail(net):
            return False
        if pending[net] or here[net] > 1 or net in self.wide:
            return False
        if sum(s.x == spot.x and s.out == spot.out for s, _ in self.todo) < LONG_ROW:
            return False
        x = spot.x + spot.out[0] * (snap(text_width(net)) + 1 + self.columns.get(spot.out, 0))
        group = Group(labels=[Label(net, x, spot.y, (-spot.out[0], 0))])
        if not self._free(group, 0.0):
            return False
        group.wires = [Wire(net, spot.x, spot.y, x, spot.y)]
        self._put(group)
        self.canvas.served({(spot.x, spot.y)})
        return True

    def _rail_pins(self, net: str, out: Dir, spots: list[Spot]) -> list[Spot]:
        """One power symbol for neighbouring pins. Returns the pins that found no room."""
        spots = sorted(spots, key=lambda s: s.x)
        runs: list[list[Spot]] = []
        for spot in spots:
            if runs and spot.x - runs[-1][-1].x <= 6:
                between = [s for s, _ in self.todo
                           if runs[-1][-1].x < s.x < spot.x and s.y == spot.y and s.out == out]  # fmt: skip
                if not between:
                    runs[-1].append(spot)
                    continue
            runs.append([spot])
        lost = []
        for run in runs:
            middle = run[(len(run) - 1) // 2]
            for far in (1, 2, 3, 5, 7, 9):
                y = middle.y + out[1] * far
                bus = middle.y + out[1]
                group = Group([groups.power(self.circuit, net, middle.x, y)])
                if len(run) > 1:
                    group.wires = [Wire(net, s.x, s.y, s.x, bus) for s in run]
                    group.wires += [
                        Wire(net, a.x, bus, b.x, bus) for a, b in itertools.pairwise(run)
                    ]
                    if y != bus:
                        group.wires.append(Wire(net, middle.x, bus, middle.x, y))
                else:
                    group.wires = [Wire(net, middle.x, middle.y, middle.x, y)]
                only = Group(group.symbols)
                if self._free(only):
                    self._put(group)
                    self.canvas.served({(s.x, s.y) for s in run})
                    break
            else:
                lost += run
        return lost

    def _rails_first(self) -> None:
        """Supply and ground pins at the sides get their symbols while there is still room."""
        rails = [t for t in self.todo if self.circuit.is_rail(t[1])]
        others = [t for t in self.todo if not self.circuit.is_rail(t[1])]
        self.todo = rails
        self._join_rest()
        self.todo = others

    def _free(self, group: Group, room: float = 0.2) -> bool:
        zero = np.array([0])
        return bool(self.canvas.clear(group, zero, zero, room)[0, 0])

    def _shape(self, net: str) -> str:
        kinds = {
            self.circuit.pin_type(r, p) for r, p in self.circuit.users[net]
            if r in {a.ref for a in self.block.anchors}
        }  # fmt: skip
        if kinds & {"output", "power_out"}:
            return "output"
        if kinds & {"bidirectional", "tri_state", "open_collector", "open_emitter"}:
            return "bidirectional"
        return "input" if "input" in kinds else "passive"

    def _flag_at(self, spot: Spot, net: str) -> bool:
        more = self.columns.get(spot.out, 0)
        for far in (2 + more, 1 + more, 3 + more, 4 + more, 6 + more):
            x, y = spot.x + spot.out[0] * far, spot.y + spot.out[1] * far
            label = Label(net, x, y, spot.out, net in self.wide, self._shape(net))
            group = Group(labels=[label])
            if self._free(group, 0.0):
                group.wires = [Wire(net, spot.x, spot.y, x, y)]
                self._put(group)
                self.canvas.served({(spot.x, spot.y)})
                return True
        return False

    # Searching

    def _grow(self) -> None:
        """Take the helper that the drawing can hold on to, until none is left."""
        while self.waiting:
            drawn = {n for n, _ in self.canvas.pins.values()}
            best = None
            for i, options in enumerate(self.waiting):
                ports = options[0].ports
                held = [p for p in ports if p.net in drawn and not self.circuit.is_rail(p.net)]
                rank = (
                    not held,
                    {"crystal": 0, "symbol": 1}.get(options[0].kind, 2),
                    len({p.net for p in ports if not self.circuit.is_rail(p.net)}) - len(held),
                    i,
                )
                if best is None or rank < best[0]:
                    best = (rank, i)
            options = self.waiting.pop(best[1])
            if best[0][0] or self.plain:
                self._put(self._named(options))
            else:
                self._attach(options)
            self._dress()
            self._rails_first()

    def _window(self, group: Group) -> tuple[np.ndarray, np.ndarray]:
        x0, y0, x1, y1 = self._extent()
        a, b, c, d = group.extent()
        reach = 12
        xs = np.arange(math.floor(x0 - c) - reach, math.ceil(x1 - a) + reach + 1)
        ys = np.arange(math.floor(y0 - d) - reach, math.ceil(y1 - b) + reach + 1)
        limit = HALF - 40
        return xs[(xs > -limit) & (xs < limit)], ys[(ys > -limit) & (ys < limit)]

    def _extent(self) -> Box:
        found = list(self.canvas.boxes)
        found += [(x, y, x, y) for x, y in self.canvas.corner]
        return union(found) if found else (0, 0, 0, 0)

    def _crowding(
        self, group: Group, xs: np.ndarray, ys: np.ndarray, own: set[str] | None = None
    ) -> np.ndarray:
        """How many free pin exits of other nets each shift would cover."""
        own = {p.net for p in group.ports} if own is None else own
        raster = np.zeros((SIZE, SIZE), dtype=np.int32)
        for (x, y), (net, _) in self.canvas.waiting.items():
            if net not in own:
                raster[2 * y + 2 * HALF, 2 * x + 2 * HALF] = 1
        sums = np.pad(raster.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        total = np.zeros((len(ys), len(xs)))
        for box in group.solids():
            x0, x1 = _span(box[0], box[2], 0.6)
            y0, y1 = _span(box[1], box[3], 0.6)
            left, right = np.clip(x0 + 2 * xs, 0, SIZE), np.clip(x1 + 2 * xs + 1, 0, SIZE)
            top = np.clip(y0 + 2 * ys, 0, SIZE)[:, None]
            bottom = np.clip(y1 + 2 * ys + 1, 0, SIZE)[:, None]
            total += sums[bottom, right] - sums[top, right] - sums[bottom, left] + sums[top, left]
        return total

    def _growth(self, group: Group, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        x0, y0, x1, y1 = self._extent()
        a, b, c, d = group.extent()
        wide = np.maximum(x1, c + xs) - np.minimum(x0, a + xs)
        high = np.maximum(y1, d + ys) - np.minimum(y0, b + ys)
        return (wide[None, :] - (x1 - x0)) * 0.12 + (high[:, None] - (y1 - y0)) * 0.16

    def _guess(self, group: Group, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        """Wire length and corners to the nearest point of each port's net."""
        total = np.zeros((len(ys), len(xs)))
        for port in group.ports:
            targets = self._targets(port.net)
            if not targets:
                continue
            best = np.full(total.shape, LONE + 12.0)
            px, py = (port.x + xs)[None, :], (port.y + ys)[:, None]
            for (tx, ty), out in targets:
                dx, dy = px - tx, py - ty
                far = np.abs(dx) + np.abs(dy)
                cost = far + np.where((dx == 0) | (dy == 0), 0.0, 3.0)
                if out != (0, 0):
                    ahead = dx * out[0] + dy * out[1]
                    cost = cost + np.where(ahead > 0, 0.0, 9.0)
                fits = np.zeros(total.shape, dtype=bool)
                for o in port.outs:
                    fits |= (-dx * o[0] - dy * o[1]) > 0
                cost = cost + np.where(fits, 0.0, 6.0) + np.where(far == 0, 30.0, 0.0)
                if out[0] and port.net not in self.circuit.silent and port.net not in self.wide:
                    # The wire should be long enough to carry its name.
                    cost = cost + np.maximum(text_width(port.net) + 2 - np.abs(dx), 0) * 1.6
                best = np.minimum(best, cost)
            total += best
        return total

    def _targets(self, net: str) -> list[tuple[Point, Dir]]:
        found = []
        for p in self.canvas.points(net):
            if p in self.canvas.pins and not self.canvas.arms(p):
                found.append((p, self.canvas.pins[p][1]))
            elif p in self.canvas.corner or len(self.canvas.arms(p)) == 2:
                found.append((p, (0, 0)))
        step = max(1, len(found) // 40)
        return found[::step]

    def _attach(self, options: list[Group]) -> None:
        best = None
        for turn, group in enumerate(options):
            xs, ys = self._window(group)
            free = self.canvas.clear(group, xs, ys, 1.6)
            if not free.any():
                free = self.canvas.clear(group, xs, ys)
            if not free.any():
                continue
            cost = self._guess(group, xs, ys) + self._growth(group, xs, ys)
            cost += 8.0 * self._crowding(group, xs, ys) + 0.5 * turn
            cost[~free] = np.inf
            for dx, dy, guess in _best_spots(cost, xs, ys, TRIES):
                if best and guess > best[0] + 10:
                    break
                moved = group.moved(dx, dy)
                trial = self._trial(moved)
                total = trial[0] + self._growth(group, np.array([dx]), np.array([dy]))[0, 0]
                total += 8.0 * self._crowding(group, np.array([dx]), np.array([dy]))[0, 0]
                total += 0.5 * turn
                if best is None or total < best[0] - 1e-9:
                    best = (total, moved, trial[1])
        if best is None or (not best[2] and options[0].kind != "symbol"):
            self._put(self._named(options))
            return
        _, group, paths = best
        self._put(group)
        for net, path in paths:
            self.canvas.draw(net, path)

    def _trial(self, group: Group) -> tuple[float, list[tuple[str, list[Point]]]]:
        """Really route the ports of the group on a copy of the drawing."""
        saved = self.canvas, self.symbols, self.labels, self.open_pins, self.todo, self.named
        self.canvas = copy.copy(self.canvas)
        for name in ("solid", "lines"):
            setattr(self.canvas, name, getattr(self.canvas, name).copy())
        for name in ("across", "along", "corner", "pins", "waiting"):
            setattr(self.canvas, name, dict(getattr(self.canvas, name)))
        self.canvas.boxes = list(self.canvas.boxes)
        self.symbols, self.labels = [], []
        self.open_pins, self.todo, self.named = list(self.open_pins), [], set()
        cost, paths = 0.0, []
        try:
            goals = {p.net: set(self.canvas.points(p.net)) for p in group.ports}
            self._put(group)
            ports = [p for p in group.ports if goals[p.net] and not self.circuit.is_rail(p.net)]
            ports.sort(key=lambda p: min(abs(p.x - x) + abs(p.y - y) for x, y in goals[p.net]))
            for port in ports:
                found = self.canvas.route(port.net, (port.x, port.y), port.outs, WIRE_LIMIT,
                                          goals[port.net])  # fmt: skip
                if found is None:
                    cost += LONE + 12.0
                    continue
                cost += found[0] + self._name_cost(port.net, found[1])
                self.canvas.draw(port.net, found[1])
                paths.append((port.net, found[1]))
        finally:
            self.canvas, self.symbols, self.labels, self.open_pins, self.todo, self.named = saved
        return cost, paths

    def _named(self, options: list[Group]) -> Group:
        if options[0].kind == "symbol":
            return self._loose(options)
        nets = [p.net for p in options[0].ports]
        return self._loose([groups.with_names(g, self.circuit, self.wide) for g in options], nets)

    def _name_cost(self, net: str, path: list[Point]) -> float:
        """A wire should have a level stretch that can carry its name."""
        if net in self.circuit.silent or net in self.wide:
            return 0.0
        run = best = fall = 0
        for a, b in itertools.pairwise(path):
            run = run + 1 if a[1] == b[1] else 0
            fall = fall + 1 if a[0] == b[0] else 0
            best = max(best, run)
            if fall > 2:
                return 0.0
        return max(text_width(net) + 2 - best, 0) * 1.6

    def _loose(self, options: list[Group], nets: list[str] | None = None) -> Group:
        """A free place close to the main symbol for something that no wire holds."""
        best = None
        pins = [
            (at, out) for at, (net, out) in sorted(self.canvas.pins.items())
            if net in (nets or ()) and not self.circuit.is_rail(net) and out != (0, 0)
        ]  # fmt: skip
        for group in options:
            xs, ys = self._window(group)
            free = self.canvas.clear(group, xs, ys, 1.6)
            a, b, c, d = group.extent()
            x0, y0, x1, y1 = self._extent()
            wide = np.maximum(x1, c + xs) - np.minimum(x0, a + xs)
            high = np.maximum(y1, d + ys) - np.minimum(y0, b + ys)
            wide, high = wide[None, :], high[:, None]
            away = np.abs(xs + a - x0)[None, :] * 0.06 + np.abs(ys + b - y1 - 2)[:, None] * 0.12
            cost = wide * high * 0.02 + np.maximum(wide - 1.6 * high, 0) * 0.5 + away
            for at, out in pins[:6]:
                # Near the pin that it belongs to, and on the side where that pin leaves.
                px, py = (a + c) / 2 + xs - at[0], (b + d) / 2 + ys - at[1]
                cost += (np.abs(px)[None, :] + np.abs(py)[:, None]) * 0.2
                cost += np.where(px[None, :] * out[0] + py[:, None] * out[1] > 0, 0.0, 12.0)
            cost += 8.0 * self._crowding(group, xs, ys)
            cost[~free] = np.inf
            for dx, dy, value in _best_spots(cost, xs, ys, 1):
                if best is None or value < best[0]:
                    best = (value, group.moved(dx, dy))
        if best is None:
            x0, _, _, y1 = self._extent()
            a, b, *_ = options[0].extent()
            return options[0].moved(snap(x0 - a), snap(y1 - b + 3))
        return best[1]

    # Finishing

    def _join_rest(self) -> None:
        """Wire the pins that are left, or give them a power symbol."""
        self.todo.sort(key=lambda t: (t[0].y, t[0].x))
        for spot, net in self.todo:
            at = (spot.x, spot.y)
            if self.canvas.arms(at):
                continue
            rail = self.circuit.is_rail(net)
            limit = 14.0 if rail else WIRE_LIMIT
            goals = None
            if rail:
                done = [p for p in self.canvas.pieces(net) if p & self.named]
                goals = set().union(*done)
            found = self.canvas.route(net, at, (spot.out,), limit, goals)
            if rail:
                # One symbol for pins that are close together.
                made = self._power_near(spot, net, found[0] - 12 if found else limit + 10)
                if made:
                    continue
            if found:
                self.canvas.draw(net, found[1])
        self.todo = []

    def _power_near(self, spot: Spot, net: str, beat: float) -> bool:
        group = groups.power_group(self.circuit, net)
        spots = []
        for along in range(1, 26):
            for aside in range(-5, 6):
                x = spot.x + spot.out[0] * along + (aside if spot.out[1] else 0)
                y = spot.y + spot.out[1] * along + (aside if spot.out[0] else 0)
                spots.append((along + abs(aside) + (3.0 if aside else 0.0), x, y))
        spots.sort()
        best = None
        tried = 0
        waiting = self.canvas.waiting
        exits = {(spot.x + spot.out[0] * k, spot.y + spot.out[1] * k) for k in (1, 2)}
        self.canvas.waiting = {p: n for p, n in waiting.items() if p not in exits}
        for guess, x, y in spots:
            if guess >= (best[0] if best else beat + 6) or tried > 12:
                break
            one = group.moved(x, y)
            if not self._free(one, 0.4):
                continue
            covered = self._crowding(one, np.array([0]), np.array([0]), set())[0, 0]
            if covered:
                continue
            tried += 1
            cost, paths = self._trial_power(one, spot, net)
            level = self.circuit.level.get(net)
            if (y < spot.y and level == 0) or (y > spot.y and level == 1):
                cost += 12.0
            if paths and (best is None or cost < best[0]):
                best = (cost, one, paths)
        self.canvas.waiting = waiting
        if best is None or best[0] > beat + 6:
            return False
        self._put(best[1])
        self.canvas.draw(net, best[2])
        return True

    def _trial_power(self, group: Group, spot: Spot, net: str) -> tuple[float, list[Point] | None]:
        saved = self.canvas.solid.copy(), dict(self.canvas.corner), dict(self.canvas.pins)
        port = group.ports[0]
        for box in group.symbols[0].boxes():
            self.canvas.block(box)
        found = None
        for out in port.outs:
            goal = {(port.x, port.y)}
            path = self.canvas.route(net, (spot.x, spot.y), (spot.out,), 60.0, goal)
            if path and path[1][-2] != (port.x - out[0], port.y - out[1]) and (
                found is None or path[0] < found[0]):  # fmt: skip
                found = path
        self.canvas.solid, self.canvas.corner, self.canvas.pins = saved
        self.canvas._sums = None
        return found if found else (math.inf, None)

    def _name_all(self) -> None:
        nets = sorted({n for n, _ in self.canvas.pins.values() if not n.startswith("open ")})
        for net in nets:
            if self.circuit.is_rail(net):
                self._name_rail(net)
                continue
            pieces = self.canvas.pieces(net)
            for piece in pieces:
                if any(p in self.named for p in piece):
                    continue
                if net in self.wide:
                    self._flag(net, piece)
                elif len(pieces) > 1 or net not in self.circuit.silent:
                    self._note(net, piece)

    def _name_rail(self, net: str) -> None:
        for piece in self.canvas.pieces(net):
            if any(p in self.named for p in piece):
                continue
            pins = [(p, self.canvas.pins[p][1]) for p in piece if p in self.canvas.pins]
            done = any(
                out != (0, 0) and self._power_near(Spot("", *p, out), net, 80.0) for p, out in pins
            )
            if not done:
                self._flag(net, piece)

    def _flag(self, net: str, piece: set[Point]) -> None:
        """A label that other blocks can see, at the nearest free place."""
        wide = net in self.wide or self.circuit.is_rail(net)
        best = None
        shape = self._shape(net)
        sides = [RIGHT, LEFT, UP, DOWN]
        starts = sorted(piece)
        # A plain name stands on its wire, so the wire has to be as long.
        for p in starts:
            arms = self.canvas.arms(p)
            pin = self.canvas.pins.get(p)
            least = 0 if wide else snap(text_width(net)) + 1
            if pin and not arms and pin[1] in self.columns:
                least += self.columns[pin[1]] + (2 if wide else 0)
            for side in sides:
                if side in arms or len(arms) >= 3:
                    continue
                if pin and not arms and pin[1] not in ((0, 0), side):
                    continue
                if pin and arms and pin[1] == (-side[0], -side[1]):
                    continue
                straight = len(arms) == 1 and (-side[0], -side[1]) in arms
                for far in range(0 if straight else 1, 26):
                    at = (p[0] + side[0] * far, p[1] + side[1] * far)
                    if far and not self._open_step(net, at, side):
                        break
                    if self.canvas._others(at, net):
                        continue
                    if far < least and side[0]:
                        continue
                    label = Label(net, *at, side, wide, shape)
                    if not wide and side[0]:
                        label = Label(net, *at, (-side[0], 0))
                    cost = far + (0.0 if side[0] else 8.0) + (0.0 if straight else 2.0)
                    if shape == "input" and side == RIGHT or shape == "output" and side == LEFT:
                        cost += 4.0
                    if best and cost >= best[0]:
                        break
                    if self._label_free(label):
                        best = (cost, label, p, at)
                        break
        if best is None:
            best = self._far_flag(net, piece, wide, shape)
        _, label, p, at = best
        self._put(Group(labels=[label]))
        if at != p:
            self.canvas.wire(Wire(net, *p, *at))

    def _far_flag(self, net: str, piece: set[Point], wide: bool, shape: str) -> tuple:
        """No straight way out, so look for a place that a bent wire reaches."""
        group = Group(
            labels=[Label(net, 0, 0, RIGHT, wide, shape)], ports=[Port(net, 0, 0, (LEFT,))]
        )
        other = Group(
            labels=[Label(net, 0, 0, LEFT, wide, shape)], ports=[Port(net, 0, 0, (RIGHT,))]
        )
        found = None
        for option in (group, other):
            xs, ys = self._window(option)
            cost = self._guess(option, xs, ys)
            cost[~self.canvas.clear(option, xs, ys, 0.3)] = np.inf
            for dx, dy, _ in _best_spots(cost, xs, ys, 25):
                moved = option.moved(dx, dy)
                path = self.canvas.route(net, (dx, dy), moved.ports[0].outs, 90.0, set(piece))
                if path and (found is None or path[0] < found[0]):
                    found = (path[0], moved.labels[0], path[1])
        if found is None:
            raise NoRoom(f"no room for the name of net {net[:40]}")
        self.canvas.draw(net, found[2])
        at = (found[1].x, found[1].y)
        return found[0], found[1], at, at

    def _open_step(self, net: str, at: Point, side: Dir) -> bool:
        back = (at[0] - side[0], at[1] - side[1])
        return self.canvas._step(back, at, side, net, set()) is not None

    def _label_free(self, label: Label) -> bool:
        x0, y0, x1, y1 = label.box
        a, b = _span(x0, x1, 0.3)
        c, d = _span(y0, y1, 0.3 if label.wide else 0.2)
        if (self.canvas.solid[c : d + 1, a : b + 1]).any():
            return False
        lines = self.canvas.lines[c : d + 1, a : b + 1]
        if label.wide or label.side[0] == 0:
            return not lines.any()
        # The wire that carries the text may start at its first letter.
        first = 2 if label.side == RIGHT else 0
        return not lines[: d - c, first : lines.shape[1] - 2 + first].any()

    def _note(self, net: str, piece: set[Point]) -> None:
        """The name written on the wire itself."""
        best = None
        for p in sorted(piece):
            arms = self.canvas.arms(p)
            if not arms:
                continue
            for side in (RIGHT, LEFT):
                label = Label(net, *p, side)
                if not self._label_free(label):
                    continue
                run = 0
                q = p
                while side in self.canvas.arms(q) and self.canvas.arms(q)[side] == net:
                    q = (q[0] + side[0], q[1] + side[1])
                    run += 1
                need = text_width(net)
                cost = max(need - run, 0) * 1.0 + (0.5 if side == LEFT else 0.0)
                cost += 0.0 if p not in self.canvas.pins else 0.4
                if self.canvas._others(p, net):
                    continue
                if best is None or cost < best[0]:
                    best = (cost, label)
        if best is None:
            self._flag(net, piece)
            return
        self._put(Group(labels=[best[1]]))

    def _picture(self) -> Picture:
        stops = {(x.x, x.y) for x in self.labels} | set(self.canvas.pins)
        wires, dots = self.canvas.finished(stops)
        return Picture(self.block.title, self.symbols, wires, self.labels, dots, self.open_pins)


def _mirrored(group: Group) -> Group:
    """Left and right swapped, for a column with a part that has a wiper."""
    swap = {"left": "right", "right": "left", "center": "center"}
    symbols = []
    for s in group.symbols:
        texts = [Text(t.text, -t.x, t.y, swap[t.align]) for t in s.texts]
        same = Placed(s.drawing, s.unit, s.part, s.net, -s.x, s.y, s.rotation, False, texts)
        pins = {p.number: p for p in same.pins()}
        if any((p.x, p.y) != (-q.x, q.y) for q in s.pins() for p in [pins[q.number]]):
            same.mirror = True
        symbols.append(same)
    ports = [Port(p.net, -p.x, p.y, tuple((-a, b) for a, b in p.outs), p.ref) for p in group.ports]
    wires = [Wire(w.net, -w.x1, w.y1, -w.x2, w.y2) for w in group.wires]
    labels = [Label(x.net, -x.x, x.y, x.side, x.wide, x.shape) for x in group.labels]
    return Group(symbols, wires, labels, ports, group.kind)


def _best_spots(
    cost: np.ndarray, xs: np.ndarray, ys: np.ndarray, count: int
) -> list[tuple[int, int, float]]:
    flat = cost.ravel()
    many = min(400, flat.size)
    order = np.argpartition(flat, many - 1)[:many]
    order = order[np.lexsort((order, flat[order]))]
    found: list[tuple[int, int, float]] = []
    for i in order:
        value = float(flat[i])
        if not math.isfinite(value) or len(found) == count:
            break
        y, x = divmod(int(i), len(xs))
        spot = (int(xs[x]), int(ys[y]))
        if any(abs(spot[0] - a) + abs(spot[1] - b) < 3 for a, b, _ in found):
            continue
        found.append((*spot, value))
    return found


def paint(
    circuit: Circuit, block: Block, wide: set[str], faces_right: bool, plain: bool = False
) -> Picture:
    """Raises NoRoom if a net cannot get its name."""
    return Painter(circuit, block, wide, faces_right, plain).run()
