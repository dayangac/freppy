from __future__ import annotations

import math

from ..ingest.geometry import segment_gap
from ..ingest.pad_shapes import pad_loops
from ..models import Design, Pad, Track, Via

Spot = tuple[float, float]


def _ends(track: Track) -> tuple[Spot, Spot]:
    return (track.x1, track.y1), (track.x2, track.y2)


def _on_pad(track: Track, pad: Pad) -> bool:
    if track.layer not in pad.layers:
        return False
    return any(segment_gap(*_ends(track), loop) <= track.width / 2 for loop in pad_loops(pad))


def _meets(track: Track, spot: Spot) -> bool:
    a, b = _ends(track)
    length = math.dist(a, b)
    along = sum((s - p) * (q - p) for s, p, q in zip(spot, a, b, strict=True))
    part = min(1.0, max(0.0, along / length**2)) if length else 0.0
    nearest = (a[0] + part * (b[0] - a[0]), a[1] + part * (b[1] - a[1]))
    return math.dist(spot, nearest) <= track.width / 2


def cut_stubs(before: Design, after: Design, pins: dict[tuple[str, str], str | None]) -> Design:
    """Drop the copper that tied moved pins to their old nets, up to the first junction."""
    # An edit lifts only the copper at the pad, so the way on from there is read from `before`.
    board = before.board
    tracks, vias = list(board.tracks), list(board.vias)
    for (ref, number), net in pins.items():
        if net is None:
            continue
        moved = [p for p in board.pads if (p.ref, p.number) == (ref, number)]
        others = [p for p in board.pads if p.net == net and p not in moved]
        for pad in moved:
            for track in [t for t in tracks if t.net == net and _on_pad(t, pad)]:
                if track in tracks:
                    spot = max(_ends(track), key=lambda s: math.dist(s, (pad.x, pad.y)))
                    _follow(track, spot, tracks, vias, others)
            vias[:] = [
                v for v in vias if v.net != net or math.dist((v.x, v.y), (pad.x, pad.y)) > v.size
            ]
    kept = {
        "tracks": _without(after.board.tracks, board.tracks, tracks),
        "vias": _without(after.board.vias, board.vias, vias),
    }
    return after.model_copy(update={"board": after.board.model_copy(update=kept)})


def _without(items: list, old: list, left: list) -> list:
    stays = set(map(id, left))
    gone = [x for x in old if id(x) not in stays]
    return [x for x in items if x not in gone]


def _follow(
    track: Track | None, spot: Spot, tracks: list[Track], vias: list[Via], others: list[Pad]
) -> None:
    while track:
        tracks.remove(track)
        if any(_on_pad(track, p) for p in others):
            return
        via = next(
            (v for v in vias if v.net == track.net and math.dist((v.x, v.y), spot) <= v.size / 2),
            None,
        )
        ahead = [
            t
            for t in tracks
            if t.net == track.net and (via or t.layer == track.layer) and _meets(t, spot)
        ]
        if len(ahead) > 1 or (ahead and not any(math.dist(e, spot) < 0.01 for e in _ends(ahead[0]))):
            return
        if via:
            vias.remove(via)
        track = ahead[0] if ahead else None
        if track:
            spot = max(_ends(track), key=lambda s: math.dist(s, spot))
