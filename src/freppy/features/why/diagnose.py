from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from ...machine.shapes import copper_layers
from ...models import Design, Machine
from ...route import unrouted
from ...route.router import _routing_layers, _rules
from ..edit.context import with_planes
from ..finish.probe import FIXED, Probe, merged
from ..finish.routes import route_rest
from ..finish.rules import BoardRules, NetRule
from .model import Cause, Pin

LINKS = 6
# Margin around the two pads and grid step, in mm: near and fine, then far and coarse.
WINDOWS = ((6.0, 0.05), (25.0, 0.1))
# A person looks first at what lies alone in the way, and last at the board edge.
FIRST = ("area", "hole", "track", "part", "own", "edge")


def limits(design: Design, machine: Machine, gaps: dict) -> BoardRules:
    """The smallest sizes that the router uses on this machine."""
    least = _rules(machine, gaps)[-1]
    layers = _routing_layers(design, machine, copper_layers(design.board))
    net = NetRule(least.gap, least.width, least.via_size, least.via_drill)
    return BoardRules(
        clearance=least.gap, width=least.width, via=least.via_size, drill=least.via_drill, ring=0,
        hole_gap=least.hole_gap, edge=least.edge, default=net, own_gaps=dict(gaps),
        side=layers[0] if len(layers) == 1 else None, copper_um=machine.copper_um,
    )  # fmt: skip


@dataclass
class Thing:
    """Something that could be taken away to see whether the way opens."""

    kind: str
    name: str
    without: Design
    ref: str = ""
    net: str = ""


def _with(design: Design, **changes) -> Design:
    return design.model_copy(update={"board": design.board.model_copy(update=changes)})


def _list(names, most: int = 3) -> str:
    names = list(dict.fromkeys(names))
    if len(names) > most:
        return f"{', '.join(names[:most])} and {len(names) - most} more"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _is_hole(design: Design, ref: str) -> bool:
    """Whether a part is nothing but a bore, with or without a copper ring."""
    pads = [p for p in design.board.pads if p.ref == ref]
    if not pads or any(p.net or not p.drill for p in pads):
        return False
    return all(not p.plated or not p.number for p in pads) or ref.rstrip("0123456789") in ("H", "MH")


def _things(design: Design, ends: tuple[str, str], net: str, box) -> Iterator[Thing]:
    board = design.board
    x0, y0, x1, y1 = box

    def near(x: float, y: float) -> bool:
        return x0 <= x <= x1 and y0 <= y <= y1

    for i, z in enumerate(board.zones):
        if z.keepout:
            rest = [o for k, o in enumerate(board.zones) if k != i]
            yield Thing("area", "a keep-out area", _with(design, zones=rest))
    for i in range(1, len(board.outline)):
        rest = [o for k, o in enumerate(board.outline) if k != i]
        yield Thing("hole", "a cut-out in the board", _with(design, outline=rest))
    refs = list(dict.fromkeys(p.ref for p in board.pads if near(p.x, p.y) and p.ref not in ends))
    holes = [r for r in refs if _is_hole(design, r)]
    for ref in holes:
        rest = [p for p in board.pads if p.ref != ref]
        yield Thing("hole", f"the hole {ref}", _with(design, pads=rest), ref=ref)
    nets = {t.net for t in board.tracks if near((t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2)}
    nets |= {v.net for v in board.vias if near(v.x, v.y)}
    for other in sorted(n for n in nets if n and n != net):
        bare = _with(design, tracks=[t for t in board.tracks if t.net != other],
                     vias=[v for v in board.vias if v.net != other])  # fmt: skip
        yield Thing("track", f"the tracks of {other}", bare, net=other)
    for ref in refs:
        if ref not in holes:
            rest = [p for p in board.pads if p.ref != ref]
            drawn = [c for c in board.copper if c.ref != ref]
            yield Thing("part", ref, _with(design, pads=rest, copper=drawn), ref=ref)
    for ref in dict.fromkeys(ends):
        rest = [p for p in board.pads if p.ref != ref or p.net == net]
        yield Thing("own", f"the other pads of {ref}", _with(design, pads=rest), ref=ref)
    if board.outline:
        yield Thing("edge", "the board edge", _with(design, outline=board.outline[1:]))


class Look:
    """Why one connection found no way."""

    def __init__(self, design: Design, rules: BoardRules, link, width: float, until: float) -> None:
        self.design, self.rules, self.link, self.until = design, rules, link, until
        self.width = width
        self.kept: dict[tuple, Probe] = {}

    def probe(self, design: Design, width: float, window) -> Probe:
        margin, step = window
        rule = self.rules.default
        return Probe(design, self.rules, self.link, width, rule.via, rule.drill, margin=margin, step=step)

    def opens(self, design: Design, width: float) -> tuple[Probe, list[int]] | None:
        for window in WINDOWS:
            probe = self.probe(design, width, window)
            if path := probe.search():
                return probe, path
        return None

    def spot(self, probe: Probe, path: list[int]) -> tuple[float, float] | None:
        """The middle of the first place where the way is shut on the real board."""
        margin = (WINDOWS[0], WINDOWS[1])[probe.grid.step > WINDOWS[0][1] + 0.02]
        if margin not in self.kept:
            self.kept[margin] = self.probe(self.design, self.width, margin)
        real, g = self.kept[margin], probe.grid
        if (real.grid.h, real.grid.w) != (g.h, g.w):
            return None
        half, run = self.width / 2 - 1e-4, []
        for i in path:
            layer, cell = divmod(i, g.n)
            if real.room[real.layers[layer]][cell // g.w, cell % g.w] < half:
                run.append(cell)
            elif run:
                break
        return tuple(round(v, 3) for v in g.point(run[len(run) // 2])) if run else None

    def free(self) -> float:
        """The widest track in mm for which there is a way now, 0 if there is none."""
        probe, low, high = self.probe(self.design, self.width, WINDOWS[0]), 0.0, self.width
        for _ in range(5):
            probe.width = (low + high) / 2
            low, high = (probe.width, high) if probe.search() else (low, probe.width)
        return low

    def openers(self) -> list[tuple[Thing, tuple[float, float] | None]]:
        ends = self.link[1].ref, self.link[2].ref
        first = self.probe(self.design, self.width, WINDOWS[0])
        blocked = first.way(path).blocked_by if (path := first.search(40.0)) else []
        likely = {s.ref for s in blocked if s.kind == "pad"} | {
            f"net {s.net}" for s in blocked if s.kind != "pad"
        }
        far = self.probe(self.design, self.width, WINDOWS[1]).box
        things = sorted(
            _things(self.design, ends, self.link[0], far),
            key=lambda t: (FIRST.index(t.kind),
                           not (t.ref in likely or f"net {t.net}" in likely)),
        )  # fmt: skip
        found = []
        for thing in things:
            if time.monotonic() > self.until:
                break
            if got := self.opens(thing.without, self.width):
                found.append((thing, self.spot(*got)))
        return found

    def crosses(self, net: str) -> bool:
        """Whether a net that was taken out has no way back once this connection is laid."""
        board = self.design.board
        bare = _with(self.design, tracks=[t for t in board.tracks if t.net != net],
                     vias=[v for v in board.vias if v.net != net])  # fmt: skip
        got = self.opens(bare, self.width)
        if got is None:
            return False
        laid = merged(bare, got[0].way(got[1]))
        before = len([m for m in unrouted(self.design) if m[0] == net])
        done = route_rest(laid, self.rules, [net], seconds=4)
        return len([m for m in unrouted(done.design) if m[0] == net]) > before

    def cause(self, need: float, why_need: str) -> Cause:
        net, a, b = self.link
        about = {
            "net": net, "a": Pin(ref=a.ref, pin=a.pin), "b": Pin(ref=b.ref, pin=b.pin),
        }  # fmt: skip
        name = f"{net} from {a.ref}.{a.pin} to {b.ref}.{b.pin}"
        thin = self.rules.default.width
        pads = {(p.ref, p.number): p for p in self.design.board.pads}
        start = pads[a.ref, a.pin]
        self.width = max(need, thin)
        if self.opens(self.design, self.width):
            return Cause(
                kind="search", title=f"{name}: there is a free way, but no track was laid",
                x=start.x, y=start.y, nets=[net], **about,
            )  # fmt: skip
        wide = self.width > thin + 1e-6 and self.opens(self.design, thin) is not None
        openers = self.openers()
        refs = list(dict.fromkeys(t.ref for t, _ in openers if t.ref))[:6]
        nets = list(dict.fromkeys([net, *(t.net for t, _ in openers if t.net)]))[:6]
        x, y = next((s for _, s in openers if s), (start.x, start.y))
        about |= {"refs": refs, "nets": nets, "x": x, "y": y}
        rule = self.room(why_need)
        if wide:
            between = f" The narrow place is at {_list([t.name for t, _ in openers])}." if openers else ""
            return Cause(
                kind="width", title=f"{name} needs a track {self.width:g} mm wide, and that does not fit",
                detail=f"{why_need}. A track of {thin:g} mm would fit.{between}", **about,
            )  # fmt: skip
        if not openers:
            return self.several(name, rule, about)
        lead = openers[0][0]
        if lead.kind == "track":
            shut = [t.net for t, _ in openers if t.kind == "track"]
            if self.rules.side and time.monotonic() < self.until and self.crosses(lead.net):
                return Cause(
                    kind="crossing", title=f"{name} has to cross {lead.net}, and there is only one copper layer",
                    detail=rule, **about,
                )  # fmt: skip
            what = "the tracks of " + " or ".join(shut[:3])
            return Cause(kind="track", title=f"{name} is shut off by {what}", detail=rule, **about)
        kind = "part" if lead.kind == "own" else lead.kind
        # Any one of these would open the way, so they shut it together.
        others = [t.name for t, _ in openers[1:3]]
        together = f" It is shut together with {_list(others)}." if others else ""
        layer = " on the only copper layer" if self.rules.side else ""
        return Cause(
            kind=kind, title=f"{name} is shut off by {lead.name}{layer}", detail=rule + together, **about
        )

    def room(self, why_need: str) -> str:
        gap = self.rules.default.clearance
        needs = self.width + 2 * gap
        text = f"A track of {self.width:g} mm with {gap:g} mm on each side needs {needs:.2f} mm"
        free = self.free()
        return f"{text}; {free + 2 * gap:.2f} mm is free." if free > 0.03 else f"{text}."

    def several(self, name: str, rule: str, about: dict) -> Cause:
        """No single thing shuts the way, so name what the cheapest way runs into."""
        probe = self.probe(self.design, self.width, WINDOWS[0])
        path = probe.search(40.0)
        if path is None:
            loose = _with(self.design, outline=[], zones=[z for z in self.design.board.zones if not z.keepout])
            probe = self.probe(loose, self.width, WINDOWS[0])
            path = probe.search(40.0)
        shapes = probe.way(path).blocked_by if path else []
        names = [f"the tracks of {s.net}" if s.kind != "pad" else s.ref for s in shapes if s.kind not in FIXED]
        about["refs"] = list(dict.fromkeys(s.ref for s in shapes if s.kind == "pad" and s.ref))[:6]
        about["nets"] = list(dict.fromkeys([about["net"], *(s.net for s in shapes if s.net)]))[:6]
        if path and (at := self.spot(probe, path)):
            about["x"], about["y"] = at
        crossed = [s.net for s in shapes if s.kind != "pad" and s.net]
        if self.rules.side and crossed:
            nets = _list([f"{n}" for n in crossed])
            title = f"{name} would have to cross {nets}, and there is only one copper layer"
            return Cause(kind="crossing", title=title, detail=rule, **about)
        what = _list(names) if names else "several parts and the board edge"
        return Cause(kind="several", title=f"{name} is shut off by {what} together", detail=rule, **about)


def open_causes(
    design: Design, machine: Machine, gaps: dict, widths: Callable[[tuple], tuple[float, str]],
    seconds: float,
) -> list[Cause]:  # fmt: skip
    """A cause for each open connection, those that a person should read first at the front."""
    rules = limits(design, machine, gaps)
    seen = with_planes(design)
    links, began = unrouted(seen), time.monotonic()
    found = []
    for n, link in enumerate(links[:LINKS]):
        left = seconds - (time.monotonic() - began)
        if left <= 0:
            break
        need, why = widths(link)
        look = Look(seen, rules, link, need, time.monotonic() + left / (min(len(links), LINKS) - n))
        found.append(look.cause(need, why))
    order = {"search": 2, "several": 1}
    found.sort(key=lambda c: order.get(c.kind, 0))
    for net, a, b in links[len(found):]:
        found.append(Cause(kind="several", title=f"{net} from {a.ref}.{a.pin} to {b.ref}.{b.pin} is open too",
                           net=net, nets=[net], a=Pin(ref=a.ref, pin=a.pin), b=Pin(ref=b.ref, pin=b.pin)))  # fmt: skip
    return found


