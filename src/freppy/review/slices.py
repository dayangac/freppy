from __future__ import annotations

import math
import re

from ..models import Cite, Design, Net, Part, PartFacts
from . import prompts

PASSIVE = {"R", "C", "L", "FB", "D", "F", "RN", "JP", "SB", "TP", "BT", "LED"}
SMALL_NET = 8
MAX_GROUP = 40
MAX_FACTS = 160
_GROUND = re.compile(r"(?:.*[/_])?(?:[ADP]?GND[AD]?|VSS|EARTH)", re.IGNORECASE)


def prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]*", ref.lstrip("#"))[0].upper()


def clean(text: str, limit: int = 120) -> str:
    return re.sub(r"[\x00-\x1f\x7f\s]+", " ", text).strip()[:limit]


def _nets(design: Design) -> dict[str, Net]:
    return {n.name: n for n in design.nets}


def _refs(net: Net | None) -> set[str]:
    return {n.ref for n in net.nodes} if net else set()


def is_wide(net: Net | None) -> bool:
    return bool(net) and (len(net.nodes) > SMALL_NET or bool(_GROUND.fullmatch(net.name)))


def _distance(a: Part, b: Part) -> float:
    if not a.placement or not b.placement:
        return math.inf
    return math.dist((a.placement.x, a.placement.y), (b.placement.x, b.placement.y))


def neighbourhood(design: Design, refs: list[str]) -> list[str]:
    """`refs`, the parts on their signal nets, passives one hop further, and decoupling."""
    parts = {p.ref: p for p in design.parts}
    nets = _nets(design)
    anchors = [parts[r] for r in refs if r in parts]
    chosen = dict.fromkeys(p.ref for p in anchors)
    touched = {p.net for a in anchors for p in a.pins if p.net}

    def signal(name: str | None) -> set[str]:
        net = nets.get(name or "")
        return set() if is_wide(net) else _refs(net) & parts.keys()

    first = sorted({r for n in touched for r in signal(n)} - chosen.keys())
    chosen.update(dict.fromkeys(first))
    for ref in first:
        if len(parts[ref].pins) <= 2 and prefix(ref) in PASSIVE:
            for pin in parts[ref].pins:
                chosen.update(dict.fromkeys(sorted(signal(pin.net))))
    # Two-pin parts across two nets of the anchor: decoupling, bulk capacitors, clamps.
    across = [
        p
        for p in design.parts
        if p.ref not in chosen and len(p.pins) == 2 and all(pin.net in touched for pin in p.pins)
    ]
    if anchors:
        across.sort(key=lambda p: min(_distance(p, a) for a in anchors))
    chosen.update(dict.fromkeys(p.ref for p in across[:12]))
    return list(chosen)[:MAX_GROUP]


def render(design: Design, refs: list[str]) -> str:
    """Compact, exact text for a slice. Nets list members outside it, so nothing is hidden."""
    nets = _nets(design)
    parts = {p.ref: p for p in design.parts}
    shown = [parts[r] for r in refs if r in parts]
    lines = ["PARTS (pin number, name, type -> net)"]
    used: dict[str, None] = {}
    for part in shown:
        head = [part.ref, clean(part.value) or "(no value)"]
        if part.mpn and part.mpn != part.value:
            head.append(f"mpn={clean(part.mpn)}")
        if part.footprint:
            head.append(f"footprint={clean(part.footprint)}")
        if part.placement:
            q = part.placement
            head.append(f"at=({q.x:g},{q.y:g})mm {q.side}")
        if part.dnp:
            head.append("NOT FITTED")
        lines.append(" ".join(head))
        for pin in part.pins:
            kind = "" if pin.etype == "unspecified" else f" {clean(pin.etype)}"
            name = f" {clean(pin.name)}" if pin.name and pin.name != pin.number else ""
            where = clean(pin.net) if pin.net else "(unconnected)"
            lines.append(f"  {pin.number}{name}{kind} -> {where}")
            if pin.net:
                used[pin.net] = None
    lines.append("NETS (parts outside this slice are listed as ref=value)")
    widths: dict[str, float] = {}
    for track in design.board.tracks if design.board else []:
        if track.net:
            widths[track.net] = min(track.width, widths.get(track.net, math.inf))
    for name in used:
        net = nets.get(name)
        nodes = net.nodes if net else []
        inside = [f"{n.ref}.{n.pin}" for n in nodes if n.ref in refs]
        outside = [
            f"{n.ref}.{n.pin}={clean(parts[n.ref].value, 30) if n.ref in parts else '?'}"
            for n in nodes
            if n.ref not in refs
        ]
        text = f"{clean(name)}: {', '.join(inside)}"
        if outside:
            more = f", and {len(outside) - 40} more" if len(outside) > 40 else ""
            text += f" | outside: {', '.join(outside[:40])}{more}"
        if name in widths:
            text += f" | narrowest track {widths[name]:g} mm"
        lines.append(text)
    return prompts.data("\n".join(lines), "design")


def render_facts(facts: dict[str, PartFacts], refs: list[str]) -> tuple[str, dict[str, Cite]]:
    """Facts for `refs` with short ids, and the citation behind each id."""
    lines: list[str] = []
    cites: dict[str, Cite] = {}

    def add(text: str, cite: Cite | None) -> None:
        if cite and len(cites) < MAX_FACTS:
            key = f"F{len(cites) + 1}"
            cites[key] = cite
            quote = clean(cite.quote, 200)
            lines.append(f'{key} {clean(text, 400)} [p.{cite.page}: "{quote}"]')

    for ref in refs:
        if ref not in facts:
            continue
        found = facts[ref]
        for r in found.requirements:
            pin = f" pin {r.number}" if r.number else ""
            add(f"{ref}{pin} requirement, {r.name}: {r.requirement}", r.cite)
        for x in found.limits:
            pin = f" pin {x.pin}" if x.pin else ""
            span = " ".join(
                f"{k}={v:g}"
                for k, v in (("min", x.min), ("typ", x.typ), ("max", x.max))
                if v is not None
            )
            add(f"{ref}{pin} {x.kind} {x.parameter}: {span} {x.unit}", x.cite)
        for p in found.pins:
            need = f"; {p.requirement}" if p.requirement else ""
            add(f"{ref} pin {p.number} {p.name}: {p.function}{need}", p.cite)
    if not lines:
        return "No datasheet facts are available for these parts.", {}
    return "Datasheet facts:\n" + prompts.data("\n".join(lines), "datasheet"), cites
