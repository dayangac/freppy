from __future__ import annotations

from collections import defaultdict

from ..models import Design, EditOp, Finding


def changes(original: Design, final: Design) -> list[tuple[EditOp, str | None]]:
    """Net edits from one design to the other, each with the value it replaces."""
    out: list[tuple[EditOp, str | None]] = []
    old_parts = {p.ref: p for p in original.parts}
    new_parts = {p.ref: p for p in final.parts}
    for ref, part in new_parts.items():
        old = old_parts.get(ref)
        if old is None:
            out.append((EditOp(op="add_part", ref=ref, part=part), None))
            continue
        if part.value != old.value:
            out.append((EditOp(op="set_value", ref=ref, value=part.value), old.value))
        if part.footprint != old.footprint:
            edit = EditOp(op="set_footprint", ref=ref, footprint=part.footprint)
            out.append((edit, old.footprint))
        for pin in part.pins:
            before = old.pin(pin.number)
            was = before.net if before else None
            if pin.net == was:
                continue
            op = "connect" if pin.net else "disconnect"
            out.append((EditOp(op=op, ref=ref, pin=pin.number, net=pin.net), was))
    out += [(EditOp(op="remove_part", ref=r), None) for r in old_parts if r not in new_parts]
    return out


def _peers(design: Design, refs: set[str]) -> dict[tuple[str, str], set[tuple[str, str]]]:
    nets = defaultdict(set)
    for part in design.parts:
        for pin in part.pins:
            if pin.net:
                nets[pin.net].add((part.ref, pin.number))
    return {
        (part.ref, pin.number): nets.get(pin.net, set()) - {(part.ref, pin.number)}
        for part in design.parts
        if part.ref in refs
        for pin in part.pins
    }


def _cut(before: Design, after: Design) -> tuple[set[str], set[tuple[str, str]]]:
    """Parts that are gone, and pins that end up connected to nothing."""
    gone = {p.ref for p in before.parts} - {p.ref for p in after.parts}
    refs = {p.ref for p in before.parts}
    old, new = _peers(before, refs), _peers(after, refs)
    pins = set()
    for part in before.parts:
        for pin in part.pins:
            key = (part.ref, pin.number)
            now = after.part(part.ref)
            left = now.pin(pin.number) if now else None
            open_ = left is None or not left.net
            if pin.net and (open_ or (old[key] and not new.get(key))):
                pins.add(key)
    return gone, pins


def removals(before: Design, after: Design, edits: list[EditOp]) -> list[str]:
    """What the edits take away, in words; a neighbour left alone on its net is not listed."""
    gone, pins = _cut(before, after)
    edited = {(e.ref, e.pin) for e in edits}
    out = [f"removes {ref}" for ref in sorted(gone)]
    out += [f"disconnects {r} pin {p}" for r, p in sorted(pins & edited) if r not in gone]
    return out


def cuts_subject(before: Design, after: Design, findings: list[Finding]) -> bool:
    """Whether a pin that one of the findings is about ends up connected to nothing."""
    _, pins = _cut(before, after)
    places = {(loc.ref, loc.pin) for f in findings for loc in f.locations if loc.ref}
    return any(pin in places or (pin[0], None) in places for pin in pins)


def only_removes(before: Design, after: Design, edits: list[EditOp]) -> bool:
    """True if the edits drop parts or connections and join nothing new.

    Judged by effect, so moving a pin to a net of its own counts as disconnecting it.
    """
    refs = {e.ref for e in edits}
    old, new = _peers(before, refs), _peers(after, refs)
    if any(new[pin] - old.get(pin, set()) for pin in new):
        return False
    gone = {p.ref for p in before.parts} - {p.ref for p in after.parts}
    return bool(gone) or any(old[pin] - new.get(pin, set()) for pin in old)
