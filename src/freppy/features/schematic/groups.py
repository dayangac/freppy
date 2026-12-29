from __future__ import annotations

import itertools

from ...models import Part
from .circuit import Chain, Circuit
from .library import Drawing, flag_symbol, power_symbol
from .shapes import (
    DOWN,
    LEFT,
    RIGHT,
    UP,
    Dir,
    Group,
    Label,
    Placed,
    Port,
    Text,
    Wire,
    overlap,
    snap,
    text_width,
)  # fmt: skip

LINE = 1.75
# Long enough for another wire to cross.
STUB = 2


def power(circuit: Circuit, net: str, x: int = 0, y: int = 0) -> Placed:
    level = circuit.level.get(net)
    drawing = power_symbol(net, ground=level == 0, below=level == -1)
    placed = Placed(drawing, 1, net=net, x=x, y=y)
    down = placed.body()[3] > y + 0.5
    # KiCad draws negative supplies upwards; a reader looks for them at the bottom.
    if level == -1 and not down:
        placed.rotation = 180
        down = True
    body = placed.body()
    spot = body[3] + 0.9 if down else body[1] - 0.9
    placed.texts = [Text(net, x, spot, "center")]
    return placed


def power_group(circuit: Circuit, net: str) -> Group:
    away = UP if circuit.level.get(net) in (0, -1) else DOWN
    return Group([power(circuit, net)], ports=[Port(net, 0, 0, (away, LEFT, RIGHT))], kind="power")


def flag(net: str, x: int, y: int) -> Placed:
    placed = Placed(flag_symbol(), 1, net=net, x=x, y=y)
    placed.texts = [Text("PWR_FLAG", x, placed.body()[1] - 0.9, "center")]
    return placed


def flags_group(circuit: Circuit, nets: list[str]) -> Group:
    group = Group(kind="flags")
    x = 0
    for net in sorted(nets, key=lambda n: (-(circuit.level.get(n) or 0), n)):
        wide = max(snap(text_width(net) / 2 + 4.5), 6)
        group.wires.append(Wire(net, x, 0, x + wide, 0))
        if circuit.is_rail(net):
            group.symbols.append(power(circuit, net, x, 0))
        else:
            group.labels.append(Label(net, x, 0, RIGHT, wide=False))
        group.symbols.append(flag(net, x + wide, 0))
        x += wide + snap(text_width(net) / 2 + 5.5)
    return group


def titled(circuit: Circuit, placed: Placed, side: str = "right") -> Placed:
    """Reference and value beside the body, both on the side that is asked for."""
    part = placed.part
    x0, y0, x1, y1 = placed.body()
    ref, value = _shown(circuit, placed), shown_value(part)
    mid = (y0 + y1) / 2
    if side == "right":
        rows = [(ref, x1 + 0.6, mid - LINE / 2, "left"), (value, x1 + 0.6, mid + LINE / 2, "left")]
    elif side == "left":
        rows = [
            (ref, x0 - 0.6, mid - LINE / 2, "right"),
            (value, x0 - 0.6, mid + LINE / 2, "right"),
        ]
    elif side == "above":
        cx = (x0 + x1) / 2
        rows = [(ref, cx, y0 - 0.9 - LINE, "center"), (value, cx, y0 - 0.9, "center")]
    else:
        cx = (x0 + x1) / 2
        rows = [(ref, cx, y0 - 0.9, "center"), (value, cx, y1 + 0.9, "center")]
    placed.texts = [Text(*r) for r in rows]
    return placed


def shown_value(part: Part) -> str:
    return part.value or "~"


def _shown(circuit: Circuit, placed: Placed) -> str:
    units = circuit.drawings[placed.part.ref].units
    if len(units) < 2:
        return placed.part.ref
    return placed.part.ref + _letter(placed.unit)


def _letter(unit: int) -> str:
    text = ""
    while unit:
        unit, rest = divmod(unit - 1, 26)
        text = chr(65 + rest) + text
    return text


def turned(circuit: Circuit, part: Part, first: str, second: str, way: Dir, mirror=False) -> Placed:
    """The part with pin `first` at 0, 0 and `second` straight behind it in direction `way`."""
    drawing: Drawing = circuit.drawings[part.ref]
    unit = next(iter(drawing.units))
    for rotation in (0, 90, 180, 270):
        placed = Placed(drawing, unit, part, rotation=rotation, mirror=mirror and rotation == 0)
        spots = {p.number: p for p in placed.pins()}
        a, b = spots[first], spots[second]
        dx, dy = b.x - a.x, b.y - a.y
        if (dx > 0) - (dx < 0) == way[0] and (dy > 0) - (dy < 0) == way[1]:
            return placed.moved(-a.x, -a.y)
    raise ValueError(f"{part.ref} cannot be turned")


def column(circuit: Circuit, chain: Chain, side: str = "right") -> Group:
    """Parts below each other, with the supply above and the ground below them."""
    group = Group(kind="column")
    y = 0
    top, bottom = chain.nets[0], chain.nets[-1]
    if circuit.is_rail(top):
        group.symbols.append(power(circuit, top, 0, 0))
        group.wires.append(Wire(top, 0, 0, 0, STUB))
        y = STUB
    else:
        group.ports.append(Port(top, 0, 0, (UP, LEFT, RIGHT), chain.links[0].part.ref))
    for i, link in enumerate(chain.links):
        placed = turned(circuit, link.part, link.top, link.bottom, DOWN).moved(0, y)
        spots = {p.number: p for p in placed.pins()}
        text_side = side
        for tap in link.taps:
            wiper = spots[tap]
            group.ports.append(Port(link.part.pin(tap).net, wiper.x, wiper.y, (wiper.out,)))
            text_side = "left" if wiper.out == RIGHT else "right"
        group.symbols.append(titled(circuit, placed, text_side))
        y = spots[link.bottom].y
        if i == len(chain.links) - 1:
            break
        net = chain.nets[i + 1]
        if len(circuit.users[net]) > 2:
            group.wires += [Wire(net, 0, y, 0, y + 1), Wire(net, 0, y + 1, 0, y + 2)]
            group.ports.append(Port(net, 0, y + 1, (LEFT, RIGHT), "tap"))
        else:
            group.wires.append(Wire(net, 0, y, 0, y + 2))
            if net not in circuit.silent:
                group.wires[-1:] = [Wire(net, 0, y, 0, y + 2), Wire(net, 0, y + 2, 0, y + 3)]
                group.labels.append(Label(net, 0, y + 2, RIGHT))
                y += 1
        y += 2
    if circuit.is_rail(bottom):
        group.wires.append(Wire(bottom, 0, y, 0, y + STUB))
        group.symbols.append(power(circuit, bottom, 0, y + STUB))
    else:
        group.ports.append(Port(bottom, 0, y, (DOWN, LEFT, RIGHT), chain.links[-1].part.ref))
    return group


def row(circuit: Circuit, chain: Chain) -> Group:
    """Parts beside each other, from left to right."""
    group = Group(kind="row")
    x = 0
    group.ports.append(Port(chain.nets[0], 0, 0, (LEFT, UP, DOWN), chain.links[0].part.ref))
    for i, link in enumerate(chain.links):
        placed = turned(circuit, link.part, link.top, link.bottom, RIGHT).moved(x, 0)
        spots = {p.number: p for p in placed.pins()}
        for tap in link.taps:
            wiper = spots[tap]
            group.ports.append(Port(link.part.pin(tap).net, wiper.x, wiper.y, (wiper.out,)))
        group.symbols.append(titled(circuit, placed, "around"))
        x = spots[link.bottom].x
        if i < len(chain.links) - 1:
            net = chain.nets[i + 1]
            long = max(3, snap(text_width(net)) + 1)
            group.wires.append(Wire(net, x, 0, x + long, 0))
            if net not in circuit.silent:
                group.labels.append(Label(net, x, 0, RIGHT))
            x += long
    group.ports.append(Port(chain.nets[-1], x, 0, (RIGHT, UP, DOWN), chain.links[-1].part.ref))
    return group


def supply_unit(circuit: Circuit, part: Part, unit: int, top: str, bottom: str) -> Group:
    """The supply pins of a chip with many units, drawn like a column."""
    placed = Placed(circuit.drawings[part.ref], unit, part)
    high = next(p for p in placed.pins() if p.out == UP)
    low = next(p for p in placed.pins() if p.out == DOWN)
    placed = placed.moved(-high.x, STUB - high.y)
    end = STUB + low.y - high.y
    x1 = placed.body()[2]
    mid = (STUB + end) / 2
    placed.texts = [Text(_shown(circuit, placed), x1 + 1.6, mid - LINE / 2),
                    Text(shown_value(part), x1 + 1.6, mid + LINE / 2)]  # fmt: skip
    group = Group([placed], kind="column")
    group.symbols += [power(circuit, top, 0, 0), power(circuit, bottom, 0, end + STUB)]
    group.wires += [Wire(top, 0, 0, 0, STUB), Wire(bottom, 0, end, 0, end + STUB)]
    return group


def bank(circuit: Circuit, top: str, bottom: str, parts: list[Group]) -> Group:
    """Columns between the same two rails, side by side on common wires."""
    if len(parts) == 1:
        return parts[0]
    group = Group(kind="bank")
    columns = []
    for one in parts:
        one.symbols = [s for s in one.symbols if not s.drawing.power]
        columns.append(one)
    low = max(max(w.box[3] for w in one.wires) for one in columns)
    x = 0
    places = []
    for one in columns:
        ext = one.extent()
        if places:
            x = max(places[-1][0] + 4, snap(places[-1][1] + 1.2 - ext[0]))
        places.append((x, x + ext[2]))
        moved = one.moved(x, 0)
        group.symbols += moved.symbols
        group.wires += moved.wires
        group.labels += moved.labels
        end = max(w.box[3] for w in moved.wires)
        if end < low:
            group.wires.append(Wire(bottom, x, int(end), x, int(low)))
    for (a, _), (b, _) in itertools.pairwise(places):
        group.wires += [Wire(top, a, 0, b, 0), Wire(bottom, a, int(low), b, int(low))]
    group.symbols += [power(circuit, top, 0, 0), power(circuit, bottom, 0, int(low))]
    return group


def crystal(circuit: Circuit, part: Part, caps: list[Part], way: Dir) -> Group:
    """The crystal upright, its nodes towards the chip in direction `way`, capacitors behind."""
    signals = [p for p in part.pins if not circuit.is_rail(p.net)]
    grounds = {p.number: p.net for p in part.pins if circuit.is_rail(p.net)}
    placed = turned(circuit, part, signals[0].number, signals[1].number, DOWN)
    spots = {p.number: p for p in placed.pins()}
    high = spots[signals[1].number].y
    grow = 2 if grounds else 1
    placed = placed.moved(0, grow)
    end = high + 2 * grow
    back = -way[0]
    group = Group(kind="crystal")
    group.symbols.append(titled(circuit, placed, "right" if way == RIGHT else "left"))
    x0, y0, x1, _ = placed.body()
    side = (x1 + 0.6, "left") if way == RIGHT else (x0 - 0.6, "right")
    if grounds:
        placed.texts = [Text(part.ref, side[0] + 2.6 * way[0], y0 + 0.1, side[1]),
                        Text(shown_value(part), side[0] + 2.6 * way[0], y0 + LINE + 0.1, side[1])]  # fmt: skip
    first, second = signals[0].net, signals[1].net
    group.wires += [Wire(first, 0, 0, 0, grow), Wire(second, 0, end - grow, 0, end)]
    group.ports += [Port(first, 0, 0, (way, UP), "tap"), Port(second, 0, end, (way, DOWN), "tap")]
    bus = None
    if caps:
        by_net = {n: c for c in caps for n in circuit.nets_of(c) if not circuit.is_rail(n)}
        bottoms = []
        for net, y in ((first, 0), (second, end)):
            cap = by_net[net]
            near = next(p.number for p in cap.pins if p.net == net)
            far = next(p for p in cap.pins if p.net != net)
            drawn = turned(circuit, cap, near, far.number, (back, 0)).moved(3 * back, y)
            tip = next(p for p in drawn.pins() if p.number == far.number)
            group.symbols.append(titled(circuit, drawn, "around"))
            group.wires.append(
                Wire(net, *sorted((0, 3 * back))[:1], y, sorted((0, 3 * back))[1], y)
            )
            bottoms.append((tip.x, y, far.net))
        bus = bottoms[0][0] + back
        ground = bottoms[0][2]
        for x, y, net in bottoms:
            group.wires.append(Wire(net, min(x, bus), y, max(x, bus), y))
        group.wires.append(Wire(ground, bus, 0, bus, end))
        group.wires.append(Wire(ground, bus, end, bus, end + 1))
        group.symbols.append(power(circuit, ground, bus, end + 1))
    met = set()
    for number, net in grounds.items():
        pin = next(p for p in placed.pins() if p.number == number)
        if (pin.x, pin.y) in met:
            continue
        met.add((pin.x, pin.y))
        if bus is not None and pin.out == (back, 0):
            group.wires.append(Wire(net, min(pin.x, bus), pin.y, max(pin.x, bus), pin.y))
        else:
            group.symbols.append(power(circuit, net, pin.x, pin.y))
    return group


def with_names(group: Group, circuit: Circuit, wide: set[str]) -> Group:
    """The group with a label on each port, so that it can stand anywhere."""
    made = Group(list(group.symbols), list(group.wires), list(group.labels), [], group.kind)
    for port in group.ports:
        if circuit.is_rail(port.net):
            continue
        solids = made.solids() + [w.box for w in made.wires]
        best = None
        for out in (*port.outs, LEFT, RIGHT, UP, DOWN):
            for far in (2, 1, 3, 4, 6, 8):
                x, y = port.x + out[0] * far, port.y + out[1] * far
                label = Label(port.net, x, y, out, port.net in wide)
                hits = sum(overlap(label.box, b) for b in solids)
                if best is None or hits < best[0]:
                    best = (hits, label)
            if best[0] == 0:
                break
        made.labels.append(best[1])
        made.wires.append(Wire(port.net, port.x, port.y, best[1].x, best[1].y))
    return made


def single(
    circuit: Circuit, part: Part, unit: int, mirror: bool = False, rotation: int = 0
) -> Group:
    """One symbol that is wired by its pins."""
    placed = Placed(circuit.drawings[part.ref], unit, part, mirror=mirror, rotation=rotation)
    corner_text(circuit, placed)
    group = Group([placed], kind="symbol")
    group.ports = [
        Port(part.pin(s.number).net, s.x, s.y, (s.out,), part.ref) for s in placed.pins()
        if part.pin(s.number) and part.pin(s.number).net
    ]  # fmt: skip
    return group


def corner_text(circuit: Circuit, placed: Placed) -> None:
    """Reference and value where no pin of the symbol leaves."""
    x0, y0, x1, y1 = placed.body()
    ref, value = _shown(circuit, placed), shown_value(placed.part)
    pins = placed.pins()
    above = [p for p in pins if p.out == UP]
    below = [p for p in pins if p.out == DOWN]
    right = [p for p in pins if p.out == RIGHT]
    left = [p for p in pins if p.out == LEFT]
    if not above and not below:
        cx = (x0 + x1) / 2
        placed.texts = [Text(ref, cx, y0 - 0.9, "center"), Text(value, cx, y1 + 0.9, "center")]
        if text_width(value) > x1 - x0 + 3 and len(pins) > 12:
            placed.texts = [
                Text(ref, cx, y0 - 0.9 - LINE, "center"),
                Text(value, cx, y0 - 0.9, "center"),
            ]
    elif not right:
        mid = (y0 + y1) / 2
        placed.texts = [Text(ref, x1 + 0.6, mid - LINE / 2), Text(value, x1 + 0.6, mid + LINE / 2)]
    elif not left:
        mid = (y0 + y1) / 2
        placed.texts = [Text(ref, x0 - 0.6, mid - LINE / 2, "right"),
                        Text(value, x0 - 0.6, mid + LINE / 2, "right")]  # fmt: skip
    elif not above:
        placed.texts = [Text(ref, x0, y0 - 0.9 - LINE), Text(value, x0, y0 - 0.9)]
    else:
        edge = max(p.x for p in above) + 1.2
        long = max(text_width(ref), text_width(value))
        if min(p.x for p in above) - 1.2 - x0 > long:
            placed.texts = [Text(ref, x0, y0 - 0.9 - LINE), Text(value, x0, y0 - 0.9)]
        else:
            x = max(edge, x1 - long)
            placed.texts = [Text(ref, x, y0 - 0.9 - LINE), Text(value, x, y0 - 0.9)]
