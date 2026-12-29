from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from ...checks.names import is_auto, is_ground, leaf, supply
from ...models import Design, Part
from .library import Drawing, drawing_of, is_wire_link

_CONNECTOR = re.compile(r"J|P|CN|CON|X|K")
_SOURCES = re.compile(r"J|P|CN|CON|BT|L|F|FB|D|USB|TP|K")
MAX_TRANSISTORS = 4


@dataclass
class Link:
    """A part between two nets, `top` and `bottom` being pin numbers."""

    part: Part
    top: str
    bottom: str
    taps: tuple[str, ...] = ()


@dataclass
class Chain:
    """Parts one after the other. `nets` has one entry more than `links`."""

    links: list[Link]
    nets: list[str]

    def flipped(self) -> Chain:
        links = [Link(k.part, k.bottom, k.top, k.taps) for k in reversed(self.links)]
        return Chain(links, self.nets[::-1])

    @property
    def refs(self) -> list[str]:
        return [k.part.ref for k in self.links]


@dataclass
class Block:
    anchors: list[Part] = field(default_factory=list)
    chains: list[Chain] = field(default_factory=list)
    crystals: list[tuple[Part, list[Part]]] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    loose: list[Part] = field(default_factory=list)
    title: str = ""

    def refs(self) -> set[str]:
        found = {p.ref for p in (*self.anchors, *self.loose)}
        found |= {r for c in self.chains for r in c.refs}
        return found | {p.ref for x, caps in self.crystals for p in (x, *caps)}


class Circuit:
    """What each net and part is for, read from names, pin types and connections."""

    def __init__(self, design: Design, titles: dict[str, str] | None = None) -> None:
        self.shown = _short_names(design)
        design = _renamed(design, self.shown)
        self.design = design
        # Names that only KiCad made up are not worth a label.
        self.silent = {new for old, new in self.shown.items() if is_auto(old)}
        self.titles = titles or {}
        self.parts = {p.ref: p for p in design.parts}
        self.drawings: dict[str, Drawing] = {p.ref: drawing_of(p) for p in design.parts}
        self.users: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for part in design.parts:
            for pin in part.pins:
                if pin.net:
                    self.users[pin.net].append((part.ref, pin.number))
        self.level = {net: self._level(net) for net in self.users}
        self.flags = self._flags()
        self.spots = self._spots()

    def _level(self, net: str) -> int | None:
        """1 for a supply, 0 for ground, -1 for a negative supply, None for a signal."""
        if is_ground(net):
            return 0
        found, volts = supply(net)
        if len(self.users[net]) < 3:
            return None
        if not found:
            # A net that feeds a chip and is held by a capacitor is a supply, whatever its name.
            fed = any(self.pin_type(*u) == "power_in" for u in self.users[net])
            held = any(_prefix(r) == "C" for r, _ in self.users[net])
            return 1 if fed and held and len(self.users[net]) >= 4 else None
        return -1 if (volts is not None and volts < 0) or net.startswith("-") else 1

    def is_rail(self, net: str | None) -> bool:
        return net is not None and self.level.get(net) is not None

    def pin_type(self, ref: str, number: str) -> str:
        pin = self.parts[ref].pin(number)
        kind = pin.etype if pin else "unspecified"
        for unit in self.drawings[ref].units.values():
            for lead in unit.leads:
                if lead.number == number:
                    return lead.etype
        return kind

    def _flags(self) -> list[str]:
        """Nets that feed power pins from a plug, battery or coil, which KiCad cannot see."""
        found = []
        for net, users in self.users.items():
            kinds = {self.pin_type(*u) for u in users}
            # A power symbol asks for a source too.
            wants = "power_in" in kinds or self.level[net] is not None
            fed = any(_SOURCES.fullmatch(_prefix(ref)) for ref, _ in users)
            if wants and "power_out" not in kinds and (fed or self.level[net] is not None):
                found.append(net)
        return found

    def _spots(self) -> dict[tuple[str, str], tuple[float, float]]:
        board = self.design.board
        return {(p.ref, p.number): (p.x, p.y) for p in board.pads if p.number} if board else {}

    def nets_of(self, part: Part) -> list[str]:
        return list(dict.fromkeys(p.net for p in part.pins if p.net))

    # Kinds of parts

    def is_connector(self, part: Part) -> bool:
        return bool(_CONNECTOR.fullmatch(_prefix(part.ref))) and not self.is_crystal(part)

    def is_crystal(self, part: Part) -> bool:
        return "Crystal" in self.drawings[part.ref].lib_id

    def is_transistor(self, part: Part) -> bool:
        return _prefix(part.ref) in ("Q", "T", "TR") and len(part.pins) <= 8

    def side(self, part: Part, net: str) -> tuple[int, int] | None:
        """Which way the pin of this net leaves the symbol."""
        for unit in self.drawings[part.ref].units.values():
            for lead in unit.leads:
                pin = part.pin(lead.number)
                if pin and pin.net == net:
                    return lead.out
        return None

    def power_unit(self, ref: str) -> tuple[int, str, str] | None:
        """The unit of a chip that has nothing but its two supply pins, and their nets."""
        units = self.drawings[ref].units
        for unit, drawn in units.items() if len(units) > 1 else ():
            nets = [(p, self.parts[ref].pin(p.number)) for p in drawn.leads if not p.hidden]
            if len(nets) != 2 or not all(q and q.net for _, q in nets):
                continue
            up = [q.net for p, q in nets if p.out == (0, -1)]
            down = [q.net for p, q in nets if p.out == (0, 1)]
            straight = len({p.x for p, _ in nets}) == 1
            if up and down and straight and self.is_rail(up[0]) and self.is_rail(down[0]):
                return unit, up[0], down[0]
        return None

    def link(self, part: Part) -> Link | None:
        """How a part sits between two nets, or None if it is not a two-ended part."""
        if self.is_connector(part) or len(self.drawings[part.ref].units) > 1:
            return None
        leads = next(iter(self.drawings[part.ref].units.values())).leads
        if len(leads) == 2 and len(part.pins) == 2:
            a, b = leads
            straight = (a.x == b.x or a.y == b.y) and a.out == (-b.out[0], -b.out[1])
            nets = [part.pin(p.number).net for p in (a, b)]
            if straight and all(nets) and nets[0] != nets[1]:
                return Link(part, a.number, b.number)
        if "Potentiometer" in self.drawings[part.ref].lib_id and len(leads) == 3:
            ends = [part.pin(n) for n in ("1", "3")]
            wiper = part.pin("2")
            if all(ends) and wiper and wiper.net and all(p.net for p in ends):
                nets = {p.net for p in (*ends, wiper)}
                if len(nets) == 3:
                    return Link(part, "1", "3", ("2",))
        return None


def _short_names(design: Design) -> dict[str, str]:
    """A name to print for each net, without sheet paths, and never the same for two nets."""
    nets = sorted({p.net for part in design.parts for p in part.pins if p.net})
    found: dict[str, str] = {}
    taken = {n for n in nets if "/" not in n and not is_auto(n)}
    for net in nets:
        if net in taken:
            found[net] = net
            continue
        if is_auto(net):
            inner = re.search(r"\((.+?)\)", net)
            name = re.sub(r"-?Pad", "_", inner[1] if inner else net).replace("(", "").strip("_- ")
        else:
            name = leaf(net) if net.startswith("/") else net
        short, count = name, 1
        while name in taken:
            count += 1
            name = f"{short}_{count}"
        taken.add(name)
        found[net] = name
    return found


def _renamed(design: Design, names: dict[str, str]) -> Design:
    parts = [
        p.model_copy(
            update={"pins": [q.model_copy(update={"net": names.get(q.net)}) for q in p.pins]}
        )
        for p in design.parts
    ]
    return design.model_copy(update={"parts": parts})


def _prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]*", ref)[0].upper()


def natural(ref: str) -> tuple:
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref))


def _chains(circuit: Circuit, links: list[Link], fixed: set[str]) -> list[Chain]:
    """Join two-ended parts over nets that nothing else uses."""
    chains = [
        Chain([k], [k.part.pin(k.top).net, k.part.pin(k.bottom).net]) for k in links
    ]  # fmt: skip
    changed = True
    while changed:
        changed = False
        ends: dict[str, list[Chain]] = defaultdict(list)
        for chain in chains:
            for net in (chain.nets[0], chain.nets[-1]):
                ends[net].append(chain)
        for net, meeting in ends.items():
            if net in fixed or len(meeting) != 2 or meeting[0] is meeting[1]:
                continue
            if len(circuit.users[net]) != 2:
                continue
            a, b = meeting
            if len(a.links) + len(b.links) > 6 or {a.nets[0], a.nets[-1]} == {
                b.nets[0],
                b.nets[-1],
            }:
                continue
            a = a if a.nets[-1] == net else a.flipped()
            b = b if b.nets[0] == net else b.flipped()
            chains = [c for c in chains if c is not meeting[0] and c is not meeting[1]]
            chains.append(Chain(a.links + b.links, a.nets + b.nets[1:]))
            changed = True
            break
    return chains


def _upright(circuit: Circuit, chain: Chain) -> Chain:
    """Supply at the top, ground at the bottom."""

    def height(net: str) -> float:
        level = circuit.level.get(net)
        return {1: 2.0, 0: 0.0, -1: -1.0, None: 1.0}[level]

    top, bottom = height(chain.nets[0]), height(chain.nets[-1])
    if top < bottom:
        return chain.flipped()
    return chain


def _dividers(circuit: Circuit, chains: list[Chain]) -> list[Chain]:
    """A part to the supply and one to ground on the same node are drawn as one column."""
    done: list[Chain] = []
    left = [_upright(circuit, c) for c in chains]

    def passive(c: Chain) -> bool:
        return all(_prefix(k.part.ref) not in ("C",) for k in c.links)

    for up in [c for c in left if circuit.is_rail(c.nets[0]) and not circuit.is_rail(c.nets[-1])]:
        if up not in left or not passive(up):
            continue
        down = next(
            (c for c in left if c is not up and c.nets[0] == up.nets[-1]
             and circuit.is_rail(c.nets[-1]) and passive(c)), None)  # fmt: skip
        if down:
            left = [c for c in left if c is not up and c is not down]
            done.append(Chain(up.links + down.links, up.nets + down.nets[1:]))
    return done + left


def _crystals(circuit: Circuit, free: dict[str, Part]) -> list[tuple[Part, list[Part]]]:
    found = []
    for part in list(free.values()):
        if not circuit.is_crystal(part):
            continue
        signals = [n for n in circuit.nets_of(part) if not circuit.is_rail(n)]
        others = [p for p in part.pins if p.net and p.net not in signals]
        if len(signals) != 2 or any(circuit.level.get(p.net) != 0 for p in others):
            continue
        if any(p.net is None for p in part.pins):
            continue
        caps = []
        for net in signals:
            for ref, _ in circuit.users[net]:
                other = free.get(ref)
                if other and _prefix(ref) == "C" and other not in caps:
                    ends = set(circuit.nets_of(other))
                    if len(ends) == 2 and any(circuit.level.get(e) == 0 for e in ends):
                        caps.append(other)
                        break
        if len(caps) != 2 or len({n for c in caps for n in circuit.nets_of(c)}) != 3:
            caps = []
        found.append((part, caps))
        for p in (part, *caps):
            del free[p.ref]
    return found


def _distance(circuit: Circuit, refs: list[str], net: str, block: Block) -> float:
    ours = [
        circuit.spots[r, p] for r, p in circuit.users[net] if r in refs and (r, p) in circuit.spots
    ]
    anchors = {a.ref for a in block.anchors}
    theirs = [
        circuit.spots[r, p]
        for r, p in circuit.users[net]
        if r in anchors and (r, p) in circuit.spots
    ]
    return min((math.dist(a, b) for a in ours for b in theirs), default=math.inf)


def _seeds(circuit: Circuit, anchors: list[Part]) -> list[Block]:
    chips = [p for p in anchors if not circuit.is_connector(p) and not circuit.is_transistor(p)]
    transistors = [p for p in anchors if circuit.is_transistor(p)]
    connectors = [p for p in anchors if circuit.is_connector(p)]
    blocks = [Block([p]) for p in chips]

    def signals(part: Part) -> set[str]:
        return {n for n in circuit.nets_of(part) if not circuit.is_rail(n)}

    reach = {p.ref: signals(p) for p in anchors}
    near: dict[str, set[str]] = {}
    for part in transistors:
        nets = set(reach[part.ref])
        # A gate resistor does not take a transistor away from its chip.
        for net in list(nets):
            for ref, _ in circuit.users[net]:
                other = circuit.parts[ref]
                if len(other.pins) == 2 and not circuit.is_connector(other):
                    nets |= signals(other)
        near[part.ref] = nets
    waiting = list(transistors)
    for part in list(waiting):
        shared = [(len(near[part.ref] & {n for a in b.anchors for n in reach[a.ref]}), -i)
                  for i, b in enumerate(blocks)]  # fmt: skip
        best = max(shared, default=(0, 0))
        block = blocks[-best[1]] if best[0] else None
        if block and sum(circuit.is_transistor(a) for a in block.anchors) < MAX_TRANSISTORS:
            block.anchors.append(part)
            waiting.remove(part)
    teams: list[Block] = []
    for part in waiting:
        team = next(
            (b for b in teams if len(b.anchors) < MAX_TRANSISTORS
             and any(near[part.ref] & near[a.ref] for a in b.anchors)), None)  # fmt: skip
        if team:
            team.anchors.append(part)
        else:
            teams.append(Block([part]))
    blocks += teams
    for part in connectors:
        nets = reach[part.ref]
        home = None
        feeds = any(circuit.level.get(n) == 1 for n in circuit.nets_of(part))
        if nets and not feeds and len(nets) <= 3 and len(part.pins) <= 6:
            homes = [
                b
                for b in blocks
                if nets <= {n for a in b.anchors for n in reach[a.ref]}
                and len(b.anchors[0].pins) <= 24
                and len({circuit.side(a, n) for a in b.anchors for n in nets} - {None}) == 1
            ]
            private = all(
                {r for r, _ in circuit.users[n] if circuit.parts[r] in anchors}
                <= {part.ref, *(a.ref for b in homes for a in b.anchors)} for n in nets
            )  # fmt: skip
            if len(homes) == 1 and private:
                home = homes[0]
        if home and sum(circuit.is_connector(a) for a in home.anchors) < 3:
            home.anchors.append(part)
        else:
            blocks.append(Block([part]))
    return blocks


def _rank(circuit: Circuit, block: Block) -> int:
    """How much a helper belongs to this block: chips first, then transistors, then plugs."""
    first = block.anchors[0] if block.anchors else None
    if first is None:
        return 3
    return 2 if circuit.is_connector(first) else 1 if circuit.is_transistor(first) else 0


def blocks_of(circuit: Circuit, apart: frozenset[str] = frozenset()) -> list[Block]:
    """`apart` names parts that need a block of their own."""
    parts = sorted(circuit.design.parts, key=lambda p: natural(p.ref))
    loose = [p for p in parts if not p.pins]
    wires = [p for p in parts if is_wire_link(p) and p.ref not in apart]
    free = {p.ref: p for p in parts if p.pins and p not in wires}
    crystals = _crystals(circuit, free)
    links = [k for p in free.values() if (k := circuit.link(p))]
    linked = {k.part.ref for k in links}
    anchors = [p for p in free.values() if p.ref not in linked]
    single = [p for p in anchors if len(p.pins) == 1]
    anchors = [p for p in anchors if len(p.pins) > 1]
    fixed = {n for n in circuit.users if circuit.is_rail(n)}
    fixed |= {p.pin(t).net for k in links for t in k.taps for p in [k.part]}
    chains = _dividers(circuit, _chains(circuit, links, fixed))
    blocks = _seeds(circuit, [p for p in anchors if p.ref not in apart])
    blocks += [Block([p]) for p in anchors if p.ref in apart]

    def owned() -> dict[str, list[Block]]:
        found: dict[str, list[Block]] = defaultdict(list)
        for block in blocks:
            for ref in block.refs():
                for net in circuit.nets_of(circuit.parts[ref]):
                    if not circuit.is_rail(net) and block not in found[net]:
                        found[net].append(block)
        return found

    def choose(nets: list[str], refs: list[str]) -> Block | None:
        owners = owned()
        votes: dict[int, list] = {}
        for net in nets:
            for block in owners.get(net, []):
                vote = votes.setdefault(id(block), [block, 0, math.inf])
                vote[1] += 1
                vote[2] = min(vote[2], _distance(circuit, refs, net, block))
        if not votes:
            return None
        order = {id(b): i for i, b in enumerate(blocks)}
        return min(votes.values(),
                   key=lambda v: (_rank(circuit, v[0]), -v[1], v[2], order[id(v[0])]))[0]  # fmt: skip

    for crystal in crystals:
        nets = [n for n in circuit.nets_of(crystal[0]) if not circuit.is_rail(n)]
        home = choose(nets, [crystal[0].ref])
        if home is None:
            blocks.append(home := Block())
        home.crystals.append(crystal)

    def signals(chain: Chain) -> list[str]:
        nets = [*chain.nets, *(k.part.pin(t).net for k in chain.links for t in k.taps)]
        return [n for n in dict.fromkeys(nets) if not circuit.is_rail(n)]

    waiting = list(chains)
    while waiting:
        rest = []
        for chain in waiting:
            nets = signals(chain)
            home = choose(nets, chain.refs)
            if home:
                home.chains.append(chain)
            else:
                rest.append(chain)
        if len(rest) == len(waiting):
            break
        waiting = rest
    islands: list[Chain] = []
    for chain in waiting:
        if any(len(circuit.users[n]) > 2 for n in signals(chain)):
            islands.append(chain)
            continue
        _give_bank(circuit, blocks, chain)
    for chain in islands:
        home = choose(signals(chain), chain.refs)
        if home is None:
            blocks.append(home := Block())
        home.chains.append(chain)
    for part in single:
        home = choose([n for n in circuit.nets_of(part) if not circuit.is_rail(n)], [part.ref])
        if home is None:
            home = next((b for b in blocks if not b.anchors and not b.chains), None)
            if home is None:
                blocks.append(home := Block())
        home.anchors.append(part)
    for i in range(0, len(wires), 6):
        blocks.append(Block(wires[i : i + 6]))
    if loose:
        blocks.append(Block(loose=loose))
    _give_flags(circuit, blocks)
    for block in blocks:
        block.title = _title(circuit, block)
    return blocks


def _give_bank(circuit: Circuit, blocks: list[Block], chain: Chain) -> None:
    """A capacitor between rails goes to the part it stands nearest to on the board."""
    net = next((n for n in (chain.nets[0], chain.nets[-1]) if circuit.level.get(n)), chain.nets[0])
    users = {r for r, _ in circuit.users[net]}
    able = [b for b in blocks if any(a.ref in users for a in b.anchors)]
    if not able:
        able = [b for b in blocks if b.anchors] or blocks
        if not able:
            blocks.append(Block())
            able = blocks
        able[0].chains.append(chain)
        return
    load = {id(b): sum(circuit.is_rail(c.nets[0]) and circuit.is_rail(c.nets[-1]) for c in b.chains)
            for b in able}  # fmt: skip
    order = {id(b): i for i, b in enumerate(blocks)}
    if circuit.spots:
        key = lambda b: (_distance(circuit, chain.refs, net, b), order[id(b)])
    else:
        key = lambda b: (_rank(circuit, b), load[id(b)], order[id(b)])
    min(able, key=key).chains.append(chain)


def _gives_out(circuit: Circuit, plug: Part) -> bool:
    """A plug with a supply that a chip on this board makes is not where the power comes in."""
    made = [n for n in circuit.nets_of(plug) if circuit.level.get(n)]
    return any(circuit.pin_type(*u) == "power_out" for n in made for u in circuit.users[n])


def _give_flags(circuit: Circuit, blocks: list[Block]) -> None:
    """A supply is marked where it comes in."""
    for net in circuit.flags:
        users = [r for r, _ in circuit.users[net]]
        having = [b for b in blocks if b.refs() & set(users)]

        def order(block: Block, net=net, users=users) -> tuple:
            plugs = [a for a in block.anchors if a.ref in users and circuit.is_connector(a)]
            signals = [n for a in plugs for n in circuit.nets_of(a) if not circuit.is_rail(n)]
            return (not plugs, any(_gives_out(circuit, a) for a in plugs), len(signals),
                    blocks.index(block))  # fmt: skip

        min(having, key=order).flags.append(net)


def _title(circuit: Circuit, block: Block) -> str:
    if block.anchors and is_wire_link(block.anchors[0]):
        return "Wire links"
    if block.anchors:
        first = block.anchors[0]
        about = circuit.titles.get(first.ref, "").strip()
        name = f"{first.ref} {first.value}".strip()
        return f"{name}: {about}"[:70] if about else name[:70]
    if block.loose:
        return "Mechanical"
    refs = sorted(block.refs(), key=natural)
    about = circuit.titles.get(refs[0], "") if refs else ""
    return (about or f"{', '.join(refs[:4])}")[:70]
