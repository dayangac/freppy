from __future__ import annotations

import time
from collections.abc import Collection

from ...machine.shapes import Shape
from ...models import Design
from .model import Open, Pin, Shut, WayOut
from .probe import Probe
from .routes import Link, Loose, lacks_strong, open_links, route_rest, usual_width
from .rules import BoardRules

# Crossing foreign copper costs this many times a free step, so a detour wins where there is one.
OVER = 40.0
THIN = 0.127
SECONDS_EACH = 12


def pin(design: Design, node) -> Pin:
    pad = next(p for p in design.board.pads if (p.ref, p.number) == (node.ref, node.pin))
    return Pin(ref=node.ref, pin=node.pin, x=pad.x, y=pad.y)


def as_open(design: Design, link: Link) -> Open:
    return Open(net=link[0], a=pin(design, link[1]), b=pin(design, link[2]))


def as_loose(piece: Loose) -> Open:
    one, two = piece.ends
    ends = [Pin(ref=s.ref or "", pin=s.pin or "", x=s.at[0], y=s.at[1]) for s in (one, two)]
    return Open(net=piece.net, a=ends[0], b=ends[1])


def explain_loose(piece: Loose) -> Shut:
    link = as_loose(piece)
    return Shut(
        link=link, obstacle="a loose piece of track that no free way reaches", nets=[piece.net],
        x=link.a.x, y=link.a.y,
        ways=[WayOut(kind="loose", text="Delete this piece in KiCad; no pad needs it", tried=True)],
    )  # fmt: skip


def _name(s: Shape) -> str:
    if s.kind == "pad":
        return f"pad {s.ref}.{s.pin}" if s.pin else f"a pad of {s.ref}"
    kind = {"track": "a track", "via": "a via", "drawing": "drawn copper"}.get(s.kind, s.kind)
    return f"{kind} of {s.net}" if s.net else kind


def _list(names: Collection[str]) -> str:
    names = list(dict.fromkeys(names))
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return ", ".join(names[:3]) + more


def explain(design: Design, rules: BoardRules, link: Link, until: float) -> Shut:
    """What stands in the way of one connection, and the cheapest changes that would open it."""
    net = link[0]
    if lacks_strong(design, rules, net):
        return _no_room_for_current(design, rules, link)
    rule = rules.of(net)
    width = usual_width(design, net, rule)
    shut = Shut(link=as_open(design, link), obstacle="")
    if rule.width < width and Probe(design, rules, link, rule.width, rule.via, rule.drill).search():
        width = rule.width
    probe = Probe(design, rules, link, width, rule.via, rule.drill)
    path = probe.search(OVER)
    if path is None:
        shut.obstacle = "the board edge, a keep-out area or a hole closes every way"
        shut.ways = [WayOut(kind="part", text=f"Move {link[1].ref} or {link[2].ref}")]
        return shut
    way = probe.way(path)
    blockers = way.blocked_by
    if not blockers:
        shut.obstacle = f"a free way of {width:g} mm exists, but KiCad's check did not accept it"
        return shut
    shut.obstacle = _list([_name(s) for s in blockers])
    shut.nets = list(dict.fromkeys(s.net for s in blockers if s.net))[:8]
    shut.refs = list(dict.fromkeys(s.ref for s in blockers if s.ref))[:8]
    if way.at:
        shut.x, shut.y = way.at
    shut.ways = _ways(design, rules, link, probe, blockers, width, until)
    return shut


def _no_room_for_current(design: Design, rules: BoardRules, link: Link) -> Shut:
    net, need = link[0], rules.strong[link[0]]
    return Shut(
        link=as_open(design, link), nets=[net],
        obstacle=f"no free way for the {need.width:g} mm track that {need.amps:g} A on {net} needs",
        ways=[WayOut(kind="room", text=f"Make more room between {link[1].ref} and {link[2].ref}, "
                                       "or join them with a copper area")],
    )  # fmt: skip


def _ways(design, rules, link, probe: Probe, blockers: list[Shape], width: float, until: float):
    """Tried changes, cheapest for the user first, then a guess if none of them helps."""
    net, rule, found = link[0], rules.of(link[0]), []

    def free(w: float, via: float, drill: float, **options) -> bool:
        return any(
            Probe(design, rules, link, w, via, drill, margin=m, step=s, **options).search()
            for m, s in ((3.0, 0.025), (6.0, 0.05))
        )

    thin = max(rules.width, THIN)
    if thin < width and free(thin, rule.via, rule.drill):
        found.append(WayOut(kind="thinner", tried=True,
                            text=f"Allow a {thin:g} mm track for {net}; {width:g} mm does not fit"))  # fmt: skip
    if rules.via < rule.via and not found and free(width, rules.via, max(rules.drill, 0.2)):
        found.append(WayOut(kind="smaller_via", tried=True,
                            text=f"Allow a {rules.via:g} mm via for {net}"))  # fmt: skip
    others = [n for n in dict.fromkeys(s.net for s in blockers if s.kind != "pad" and s.net) if n]
    if others and len(others) <= 4 and time.monotonic() < until and _relaid(design, rules, link, others):
        found.append(WayOut(kind="tracks", tried=True,
                            text=f"Let the tracks of {_list(others)} be laid again"))  # fmt: skip
    if time.monotonic() < until:
        for ref in dict.fromkeys(s.ref for s in blockers if s.kind == "pad" and s.ref):
            if ref in (link[1].ref, link[2].ref):
                continue
            if free(width, rule.via, rule.drill, without_ref=ref):
                found.append(WayOut(kind="part", tried=True, text=f"Move {ref} away from here"))
                break
    if not rules.side and probe.needs_layer():
        found.append(WayOut(kind="layer", tried=True, text=f"Allow another copper layer for {net}"))
    if not found:
        ref = next((s.ref for s in blockers if s.ref), link[1].ref)
        found.append(WayOut(kind="room", text=f"Make more room around {ref}"))
    return found


def _relaid(design: Design, rules: BoardRules, link: Link, others: list[str]) -> bool:
    """Whether everything fits when the tracks of the nets in the way may be laid anew."""
    board = design.board
    if any(z.net in others and not z.keepout for z in board.zones):
        return False
    before = len(open_links(design))
    cleared = design.model_copy(
        update={
            "board": board.model_copy(
                update={
                    "tracks": [t for t in board.tracks if t.net not in others],
                    "vias": [v for v in board.vias if v.net not in others],
                }
            )
        }
    )
    trial = route_rest(cleared, rules, [link[0], *others], seconds=SECONDS_EACH)
    return len(open_links(trial.design)) < before


def explain_all(design: Design, rules: BoardRules, links: list[Link], seconds: float) -> list[Shut]:
    until = time.monotonic() + seconds
    return [explain(design, rules, link, until) for link in links]


