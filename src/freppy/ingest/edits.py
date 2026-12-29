from __future__ import annotations

from copy import deepcopy

from freppy.models import Board, Copper, Design, EditOp, Pad, Part, Pin, Track, Via, Zone

from .geometry import polygons_within, segment_gap
from .nets import build_nets, clean_net
from .pad_shapes import pad_loops

NEEDS_REROUTING = "needs rerouting:"
NEEDS_REFILLING = "zones need refilling:"
# Copper this close to a pad on another net would break most clearance rules.
_CLEARANCE = 0.2


def _need(edit: EditOp, *names: str) -> None:
    missing = [n for n in names if getattr(edit, n) in (None, "")]
    if missing:
        raise ValueError(f"{edit.op} on {edit.ref or '?'} needs {', '.join(missing)}")


def _part(design: Design, ref: str) -> Part:
    part = design.part(ref)
    if part is None:
        raise ValueError(f"Unknown part {ref}")
    return part


def _pin(design: Design, edit: EditOp) -> Pin:
    _need(edit, "pin")
    pin = _part(design, edit.ref).pin(edit.pin)
    if pin is None:
        raise ValueError(f"{edit.ref} has no pin {edit.pin}")
    return pin


def _warn(design: Design, what: str) -> None:
    board = design.board
    text = f"{NEEDS_REROUTING} {what}"
    if board and (board.tracks or board.vias or board.zones) and text not in design.warnings:
        design.warnings.append(text)


def _touches(pad: Pad, zone: Zone) -> bool:
    if not set(pad.layers) & set(zone.layers):
        return False
    return any(polygons_within(loop, zone.polygon, _CLEARANCE) for loop in pad_loops(pad))


def _clear_fills(design: Design, nets: set[str | None], pads: list[Pad]) -> None:
    """Forget saved fills on these nets or around these pads, which KiCad must compute again."""
    named = {n for n in nets if n}
    for zone in design.board.zones if design.board else []:
        if zone.keepout or not zone.polygon:
            continue
        if zone.net in named or any(_touches(pad, zone) for pad in pads):
            zone.filled = {}
            text = f"{NEEDS_REFILLING} {f'net {zone.net}' if zone.net else 'no net'}"
            if text not in design.warnings:
                design.warnings.append(text)


def _lift_copper(board: Board, pad: Pad) -> None:
    """Drop tracks, vias and board drawings that would join this pad to the net it is leaving."""
    old, layers = pad.net, {n for n in pad.layers if n.endswith(".Cu")}
    # KiCad's name for an open pin belongs to that pad alone, so all of its copper goes.
    whole = clean_net(old) is None
    loops = pad_loops(pad)

    def stays(item: Track | Via | Copper) -> bool:
        if old is None or item.net != old:
            return True
        if whole:
            return False
        if isinstance(item, Copper):
            return item.layer not in layers or not any(
                polygons_within(item.polygon, loop, _CLEARANCE) for loop in loops
            )
        if isinstance(item, Track):
            on, reach = {item.layer}, item.width / 2
            a, b = (item.x1, item.y1), (item.x2, item.y2)
        else:
            on, reach = set(item.layers), item.size / 2
            a = b = (item.x, item.y)
        near = reach + _CLEARANCE
        return not (on & layers) or all(segment_gap(a, b, loop) > near for loop in loops)

    board.tracks = [t for t in board.tracks if stays(t)]
    board.vias = [v for v in board.vias if stays(v)]
    board.copper = [c for c in board.copper if stays(c)]


def _set_net(design: Design, ref: str, pin: Pin, name: str | None) -> None:
    nets = {pin.net, name}
    moved = []
    pin.net = name
    if name:
        pin.no_connect = False
    for pad in design.board.pads if design.board else []:
        if pad.ref == ref and pad.number == pin.number:
            if pad.net != name:
                nets.add(clean_net(pad.net))
                _lift_copper(design.board, pad)
                moved.append(pad)
            pad.net = name
    for net in sorted(n for n in nets if n):
        _warn(design, f"net {net}")
    _clear_fills(design, nets, moved)


def _connect(design: Design, edit: EditOp) -> None:
    _need(edit, "pin", "net")
    pin = _pin(design, edit)
    if pin.net == edit.net:
        raise ValueError(f"{edit.ref} pin {edit.pin} is already on {edit.net}")
    _set_net(design, edit.ref, pin, edit.net)


def _disconnect(design: Design, edit: EditOp) -> None:
    pin = _pin(design, edit)
    if pin.net is None:
        raise ValueError(f"{edit.ref} pin {edit.pin} is not connected")
    if edit.net is not None and edit.net != pin.net:
        raise ValueError(f"{edit.ref} pin {edit.pin} is on {pin.net}, not {edit.net}")
    _set_net(design, edit.ref, pin, None)


def _set_value(design: Design, edit: EditOp) -> None:
    _need(edit, "value")
    _part(design, edit.ref).value = edit.value


def _drop_pads(design: Design, ref: str) -> None:
    if design.board:
        gone = [p for p in design.board.pads if p.ref == ref]
        design.board.pads = [p for p in design.board.pads if p.ref != ref]
        design.board.copper = [c for c in design.board.copper if c.ref != ref]
        _clear_fills(design, {p.net for p in gone}, gone)


def _set_footprint(design: Design, edit: EditOp) -> None:
    _need(edit, "footprint")
    part = _part(design, edit.ref)
    if part.footprint != edit.footprint:
        part.footprint = edit.footprint
        part.joined = []
        # The new pad geometry is unknown until the board is updated in the EDA tool.
        _drop_pads(design, edit.ref)
        _warn(design, f"part {edit.ref} has a new footprint")


def _add_part(design: Design, edit: EditOp) -> None:
    _need(edit, "ref", "part")
    if edit.part.ref != edit.ref:
        raise ValueError(f"add_part ref {edit.ref} does not match part {edit.part.ref}")
    if design.part(edit.ref):
        raise ValueError(f"Part {edit.ref} already exists")
    part = edit.part.model_copy(deep=True)
    numbers = [p.number for p in part.pins]
    if len(numbers) != len(set(numbers)):
        raise ValueError(f"Part {edit.ref} repeats a pin number")
    for pin in part.pins:
        pin.net = pin.net or None
    design.parts.append(part)
    _warn(design, f"part {part.ref} is not on the board")


def _remove_part(design: Design, edit: EditOp) -> None:
    part = _part(design, edit.ref)
    design.parts = [p for p in design.parts if p is not part]
    _drop_pads(design, edit.ref)
    _warn(design, f"part {edit.ref} was removed")


_OPS = {
    "connect": _connect,
    "disconnect": _disconnect,
    "set_value": _set_value,
    "set_footprint": _set_footprint,
    "add_part": _add_part,
    "remove_part": _remove_part,
}


def apply_edits(design: Design, edits: list[EditOp]) -> Design:
    # Fills can hold millions of points and are only ever replaced whole, so they are shared.
    fills = [z.filled for z in design.board.zones] if design.board else []
    result = deepcopy(design, {id(f): f for f in fills})
    for edit in edits:
        _OPS[edit.op](result, edit)
    result.nets = build_nets(result.parts)
    return result
