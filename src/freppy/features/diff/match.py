from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable

from ...models import Design, Part

NEAR = 0.001
TURN = 0.01
_AUTO = re.compile(r"^(?:.*/)?(?:Net-\(|unconnected-\()")
_REPEAT = re.compile(r"^(.*)_\d+$")

PinKey = tuple[str, str]


def is_auto(net: str | None) -> bool:
    """KiCad makes these names from a part's name, so they change on their own."""
    return bool(net and _AUTO.match(net))


def same_place(a: Part, b: Part, shift: tuple[float, float] = (0, 0)) -> bool:
    p, q = a.placement, b.placement
    if p is None or q is None:
        return False
    return p.side == q.side and math.hypot(p.x + shift[0] - q.x, p.y + shift[1] - q.y) <= NEAR


def turned(a: float, b: float) -> float:
    by = (b - a) % 360
    return by - 360 if by > 180 else by


def _kinds(design: Design) -> Callable[[str | None], object]:
    """A net's identity without part names: its own name, or for an invented one its members."""
    members: dict[str, list] = defaultdict(list)
    for part in design.parts:
        for pin in part.pins:
            if is_auto(pin.net):
                members[pin.net].append((part.footprint or "", part.value, pin.number))
    invented = {net: tuple(sorted(found)) for net, found in members.items()}
    return lambda net: invented.get(net, net)


def _signature(part: Part, kind: Callable[[str | None], object]) -> tuple:
    pins = tuple(sorted((p.number, str(kind(p.net))) for p in part.pins))
    return part.footprint or "", part.value, pins


def base_ref(ref: str, refs: set[str]) -> str:
    """The name without the number that the reader adds to repeated names."""
    found = _REPEAT.match(ref)
    return found[1] if found and found[1] in refs else ref


def shift_of(a: Design, b: Design) -> tuple[float, float]:
    """How far the whole board was moved on its sheet, or zero."""
    new = {p.ref: p.placement for p in b.parts if p.placement}
    moves = Counter(
        (round(q.x - p.placement.x, 3) + 0.0, round(q.y - p.placement.y, 3) + 0.0)
        for p in a.parts
        if p.placement and (q := new.get(p.ref))
    )
    if not moves:
        return 0.0, 0.0
    (dx, dy), votes = moves.most_common(1)[0]
    if (dx, dy) == (0, 0) or votes < 3 or votes < 0.8 * moves.total():
        return 0.0, 0.0
    if not (a.board and b.board and a.board.outline and b.board.outline):
        return 0.0, 0.0
    old, now = (_corner(d.board.outline) for d in (a, b))
    fits = math.hypot(old[0] + dx - now[0], old[1] + dy - now[1]) <= 0.01
    return (dx, dy) if fits else (0.0, 0.0)


def _corner(loops: list) -> tuple[float, float]:
    return min(p[0] for loop in loops for p in loop), min(p[1] for loop in loops for p in loop)


def match_parts(
    a: Design,
    b: Design,
    ids_a: dict[str, str] | None = None,
    ids_b: dict[str, str] | None = None,
    shift: tuple[float, float] = (0, 0),
) -> dict[str, str]:
    """Old name to new name for every part that both designs have."""
    old, new = {p.ref: p for p in a.parts}, {p.ref: p for p in b.parts}
    pairs: dict[str, str] = {}
    left, right = dict.fromkeys(old), dict.fromkeys(new)

    def join(ref: str, other: str) -> None:
        pairs[ref] = other
        del left[ref], right[other]

    ids_a, ids_b = ids_a or {}, ids_b or {}
    by_id = {i: r for r, i in ids_b.items() if r in new}
    shared = [r for r, i in ids_a.items() if i in by_id and r in old]
    # Two layouts of one circuit have ids of their own; one file with a history shares most.
    known = len(shared) >= max(1, min(len(ids_a), len(ids_b)) / 2)
    if known:
        for ref in shared:
            if by_id[ids_a[ref]] in right:
                join(ref, by_id[ids_a[ref]])

    kind_a, kind_b = _kinds(a), _kinds(b)
    groups: dict[tuple, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
    for ref in left:
        groups[_signature(old[ref], kind_a)][0].append(ref)
    for ref in right:
        groups[_signature(new[ref], kind_b)][1].append(ref)
    for mine, theirs in groups.values():
        if mine and theirs:
            for ref, other in _cheapest(mine, theirs, old, new, shift):
                join(ref, other)
    for ref in [r for r in left if r in right]:
        join(ref, ref)
    for ref in list(left):
        twin = next(
            (
                o
                for o in right
                if old[ref].footprint == new[o].footprint and same_place(old[ref], new[o], shift)
            ),
            None,
        )
        if twin:
            join(ref, twin)
    if not known:
        # The same connections under another name and in another place.
        rest: dict[tuple, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
        for ref in left:
            rest[_signature(old[ref], kind_a)][0].append(ref)
        for ref in right:
            rest[_signature(new[ref], kind_b)][1].append(ref)
        for mine, theirs in rest.values():
            if len(mine) == len(theirs) == 1 and any(p.net for p in old[mine[0]].pins):
                join(mine[0], theirs[0])
    return pairs


def _cheapest(
    mine: list[str], theirs: list[str], old: dict[str, Part], new: dict[str, Part], shift
) -> list[tuple[str, str]]:
    """Pairs of equal parts, by name or by place, whichever explains more with less."""

    def by_ref(left: list[str], right: list[str]) -> list[tuple[str, str]]:
        return [(r, r) for r in left if r in right]

    def by_place(left: list[str], right: list[str]) -> list[tuple[str, str]]:
        free, found = list(right), []
        for ref in left:
            here = [o for o in free if same_place(old[ref], new[o], shift)]
            if here:
                other = ref if ref in here else here[0]
                free.remove(other)
                found.append((ref, other))
        return found

    def both(first: Callable, second: Callable) -> list[tuple[str, str]]:
        found = first(mine, theirs)
        done_a, done_b = {x for x, _ in found}, {y for _, y in found}
        return found + second(
            [r for r in mine if r not in done_a], [r for r in theirs if r not in done_b]
        )

    def cost(pairs: list[tuple[str, str]]) -> float:
        lost = len(mine) + len(theirs) - 2 * len(pairs)
        renames = sum(x != y for x, y in pairs)
        moves = sum(
            bool(old[x].placement and new[y].placement) and not same_place(old[x], new[y], shift)
            for x, y in pairs
        )
        return 2 * lost + renames + 1.001 * moves

    return min((both(by_place, by_ref), both(by_ref, by_place)), key=cost)


def match_nets(a: Design, b: Design, parts: dict[str, str]) -> dict[str, str]:
    """Old net name to the name of its counterpart. Equal connections win over equal names."""
    kept = set(parts.values())
    old = _members(a, lambda ref: parts.get(ref))
    new = _members(b, lambda ref: ref if ref in kept else None)
    pairs: dict[str, str] = {}
    by_pins = {frozenset(pins): net for net, pins in new.items() if pins}
    taken: set[str] = set()

    def join(net: str, other: str) -> None:
        pairs[net] = other
        taken.add(other)

    for net, pins in old.items():
        if pins and (other := by_pins.get(frozenset(pins))):
            join(net, other)
    for net in old:
        free = net not in pairs and net in new and net not in taken
        if free and (not is_auto(net) or old[net] & new[net]):
            join(net, net)
    ranked = sorted(
        (
            (-len(pins & new[other]) / len(pins | new[other]), net, other)
            for net, pins in old.items()
            if net not in pairs
            for other in new
            if other not in taken and pins & new[other]
        ),
    )
    for score, net, other in ranked:
        if -score >= 0.5 and net not in pairs and other not in taken:
            join(net, other)
    return pairs


def _members(design: Design, rename: Callable[[str], str | None]) -> dict[str, set[PinKey]]:
    found: dict[str, set[PinKey]] = {}
    for part in design.parts:
        ref = rename(part.ref)
        for pin in part.pins:
            if pin.net:
                pins = found.setdefault(pin.net, set())
                if ref is not None:
                    pins.add((ref, pin.number))
    return found


def names(items: Iterable[str], most: int = 6) -> str:
    listed = list(dict.fromkeys(items))
    more = len(listed) - most
    return ", ".join(listed[:most]) + (f" and {more} more" if more > 0 else "")
