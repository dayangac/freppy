from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field

from ...machine.shapes import board_shapes, copper_layers, fills, on_layers, pad_cores, pad_ring
from ...models import Design, Model, Pad
from .area import Area, Blob, Grid, blob, farthest
from .gerber import Gerber, GerberError, Hole, read_drill, read_gerber

# Round shapes are drawn as short lines on both sides, which costs a few micrometres.
TOLERANCE = 0.01
# freppy keeps arcs of the board edge as longer lines than KiCad draws.
EDGE_TOLERANCE = 0.1
# KiCad joins the ends of edge lines that are this close.
JOINED = 0.01
CELLS = 6_000_000
# None of the makers that freppy knows etches a smaller gap.
LEAST_GAP = 0.05
# The least part of a pad that an opening must leave free. Paste is often made smaller on purpose.
LEAST_OPEN = {"Mask": 0.5, "Paste": 0.2}
PARTLY = 0.9
SPOTS = 20
FINEST = 0.04
FUNCTION = {
    "F.Mask": "Soldermask,Top", "B.Mask": "Soldermask,Bot", "F.Paste": "Paste,Top",
    "B.Paste": "Paste,Bot", "F.Silkscreen": "Legend,Top", "B.Silkscreen": "Legend,Bot",
    "Edge.Cuts": "Profile",
}  # fmt: skip


class LayerProof(Model):
    """`difference` in mm is the farthest that one drawing reaches outside the other, at `x, y`."""

    layer: str
    file: str
    compared: str
    ok: bool
    difference: float | None = None
    x: float | None = None
    y: float | None = None
    step: float | None = None
    shapes: int = 0
    problem: str = ""
    reason: str = ""
    refs: list[str] = Field([])
    # Pads that the solder mask covers in part, as some footprints want it.
    partly: list[str] = Field([])
    # Pieces of text drawn in copper, which the board as freppy holds it does not have.
    text: int = 0
    state: Literal["pass", "fail", "not checked"] = "fail"


class Proof(Model):
    ok: bool
    layers: list[LayerProof]
    tolerance: float = TOLERANCE


def held_copper(design: Design, layer: str) -> Area:
    """The copper of one layer as freppy holds it, fills included."""
    board = design.board
    stack = copper_layers(board)
    bare = {i for i, p in enumerate(board.pads) if p.drill and not p.plated and pad_ring(p) <= 5e-4}
    shapes = [
        s for s in [*board_shapes(design), *fills(board)]
        if s.kind != "hole" and layer in s.layers and not (s.kind == "pad" and s.index in bare)
    ]  # fmt: skip
    drawn = [c.polygon for c in board.copper
             if layer in on_layers([c.layer], stack) and len(c.polygon) > 2]  # fmt: skip
    return Area([blob(s.points, s.radius) for s in shapes] + [blob(p) for p in drawn])


def _step(box) -> float:
    return max(FINEST, math.sqrt((box[2] - box[0]) * (box[3] - box[1]) / CELLS))


def _around(*areas: Area) -> tuple[float, float, float, float] | None:
    boxes = np.array([a.box for a in areas if a.box])
    return (*boxes[:, :2].min(0), *boxes[:, 2:].max(0)) if len(boxes) else None


def compare(made: Area, held: Area) -> tuple[float, tuple[float, float] | None, float]:
    """Largest difference between two drawings in mm, where, and the grid that was used."""
    box = _around(made, held)
    if box is None:
        return 0.0, None, FINEST
    grid = Grid(box, _step(box))
    worst = max(farthest(made, held, grid), farthest(held, made, grid), key=lambda f: f[0])
    return *worst, grid.step


def _text(gerber: Gerber, held: Area) -> list[Blob]:
    """Copper that the file calls no conductor and that freppy does not hold."""
    return [
        b for b in (gerber.blobs[i] for i in sorted(gerber.idle))
        if (held.distance(Area([b]).rim(0.2), 0.1) > TOLERANCE).any()
    ]  # fmt: skip


def _beside(design: Design, layer: str, text: list[Blob]) -> tuple[float, float, float] | None:
    """How near text drawn in copper comes to copper of a net, if less than LEAST_GAP, and where."""
    shapes = [*board_shapes(design), *fills(design.board)]
    nets = Area([blob(s.points, s.radius) for s in shapes
                 if s.net and s.kind != "hole" and layer in s.layers])  # fmt: skip
    p = np.vstack([q for b in text for q in (Area([b]).rim(0.05), b.points)])
    near = nets.distance(p, 0.1)
    i = int(near.argmin())
    return (float(near[i]), *map(float, p[i])) if near[i] < LEAST_GAP else None


def _function(layer: str, copper: list[str]) -> str:
    if layer in FUNCTION:
        return FUNCTION[layer]
    at = copper.index(layer) + 1
    side = "Top" if layer == "F.Cu" else "Bot" if layer == "B.Cu" else "Inr"
    return f"Copper,L{at},{side}"


def _says_other(layer: str, gerber: Gerber, stack: list[str]) -> str:
    said, wanted = gerber.attributes.get("FileFunction", ""), _function(layer, stack)
    if not said:
        return "the file does not say which layer it is"
    return "" if said.startswith(wanted) else f"the file says it is {said[:40]}, not {wanted}"


def _outline(design: Design) -> Area:
    loops = [[*map(tuple, loop)] for loop in design.board.outline if len(loop) > 1]
    pairs = [(a, b) for loop in loops for a, b in zip(loop, loop[1:] + loop[:1], strict=True)]
    return Area([blob([a, b]) for a, b in pairs if a != b])


def _misnamed(design: Design, layer: str, gerber: Gerber) -> list[tuple[str, str, float, float]]:
    """Pads that the file gives the name of another pad."""
    stack = copper_layers(design.board)
    pads = [p for p in design.board.pads if layer in on_layers(p.layers, stack)]
    if not pads or not gerber.pins:
        return []
    at = np.array([(p.x, p.y) for p in pads])
    found = []
    for ref, number, x, y in gerber.pins:
        here = [pads[i] for i in np.flatnonzero(np.hypot(*(at - (x, y)).T) < TOLERANCE)]
        # freppy numbers parts that share a reference: R1, R1_2.
        same = re.compile(re.escape(ref) + r"(_\d+)?")
        if here and not any(p.number == number and same.fullmatch(p.ref) for p in here):
            found.append((f"{here[0].ref}.{here[0].number}", f"{ref}.{number}", x, y))
    return found


def _thin(area: Area) -> Area:
    """The middle line of what was drawn; the width of the edge line says nothing."""
    return Area([Blob(b.points, 0.0) for b in area.blobs])


def open_end(edge: Area) -> tuple[float, float] | None:
    """A place where the drawn outline stops: every end must meet another one."""
    ends = [p for b in edge.blobs if len(b.points) > 1 for p in (b.points[0], b.points[-1])]
    left: dict[tuple[int, int], list[np.ndarray]] = {}
    for p in ends:
        cx, cy = int(p[0] // JOINED), int(p[1] // JOINED)
        near = [(c, i) for a in (-1, 0, 1) for b in (-1, 0, 1)
                for c in [left.get((cx + a, cy + b), [])]
                for i, q in enumerate(c) if math.dist(p, q) <= JOINED]  # fmt: skip
        if near:
            cell, i = min(near, key=lambda n: math.dist(p, n[0][n[1]]))
            cell.pop(i)
        else:
            left.setdefault((cx, cy), []).append(p)
    return next(((float(c[0][0]), float(c[0][1])) for c in left.values() if c), None)


def _spots(pad: Pad) -> np.ndarray:
    """Points spread evenly over the copper of a pad."""
    own = Area([blob(points, radius) for points, radius in pad_cores(pad)])
    x0, y0, x1, y1 = own.box
    part = (np.arange(SPOTS) + 0.5) / SPOTS
    x, y = np.meshgrid(x0 + part * (x1 - x0), y0 + part * (y1 - y0))
    p = np.column_stack([x.ravel(), y.ravel()])
    return p[own.distance(p, 0.1) <= 0]


def _free(pads: list[Pad], area: Area) -> list[float]:
    """The part of each pad that lies in an opening."""
    spots = [_spots(p) for p in pads]
    open_ = area.distance(np.vstack(spots), 0.1) <= 0
    cuts = np.cumsum([len(s) for s in spots])[:-1]
    return [float(o.mean()) if len(o) else 1.0 for o in np.split(open_, cuts)]


def _windows(design: Design, layer: str, area: Area) -> tuple[bool, str, list[Pad], list[Pad]]:
    """Whether every pad has its opening, in words; the pads at fault and those covered in part."""
    side, kind = layer.split(".")
    names = {layer, f"*.{kind}", f"F&B.{kind}"}
    pads = [p for p in design.board.pads if names & set(p.layers)]
    if not pads:
        return True, "no pad needs an opening", [], []
    far = area.distance(np.array([(p.x, p.y) for p in pads]), 0.1) if area.blobs else None
    missing = [i for i in range(len(pads)) if far is None or far[i] > TOLERANCE]
    gone = set(missing)
    free = _free(pads, area) if area.blobs else [0.0] * len(pads)
    small = [i for i, f in enumerate(free) if f < LEAST_OPEN[kind] and i not in gone]
    said = []
    if missing:
        first = pads[missing[0]]
        said.append(f"{len(missing)} of {len(pads)} pads have no opening on {side}, first "
                    f"{first.ref}.{first.number}")  # fmt: skip
    if small:
        worst = pads[min(small, key=lambda i: free[i])]
        what = "solder mask covers" if kind == "Mask" else "paste is missing on"
        said.append(f"{what} most of {len(small)} of {len(pads)} pads on {side}, worst "
                    f"{worst.ref}.{worst.number} with {min(free[i] for i in small):.0%} free")  # fmt: skip
    if said:
        return False, "; ".join(said), [pads[i] for i in (*missing, *small)], []
    partly = [p for f, p in zip(free, pads, strict=True) if kind == "Mask" and f < PARTLY]
    return True, f"an opening at each of {len(pads)} pads, at least {min(free):.0%} of each free", [], partly


def board_holes(design: Design) -> list[Hole]:
    found = []
    for p in design.board.pads:
        if not p.drill:
            continue
        w, h = p.drill, p.drill_height or p.drill
        a = math.radians(p.rotation)
        dx, dy = p.drill_offset

        def at(x: float, y: float, p=p, a=a) -> tuple[float, float]:
            return (
                p.x + x * math.cos(a) + y * math.sin(a),
                p.y + y * math.cos(a) - x * math.sin(a),
            )

        long = abs(w - h) / 2
        ends = [(dx - long, dy), (dx + long, dy)] if w > h else [(dx, dy - long), (dx, dy + long)]
        found.append(Hole(*at(*ends[0]), *at(*ends[1]), min(w, h), p.plated))
    return found + [Hole(v.x, v.y, v.x, v.y, v.drill, True) for v in design.board.vias]


def _apart(a: Hole, b: Hole) -> float:
    straight = max(math.dist((a.x, a.y), (b.x, b.y)), math.dist((a.x2, a.y2), (b.x2, b.y2)))
    crossed = max(math.dist((a.x, a.y), (b.x2, b.y2)), math.dist((a.x2, a.y2), (b.x, b.y)))
    return max(min(straight, crossed), abs(a.diameter - b.diameter))


def compare_holes(
    made: list[Hole], held: list[Hole]
) -> tuple[float, tuple[float, float] | None, str]:
    """Pairs each hole of the board with one in the file, nearest first."""
    if len(made) != len(held):
        few, many = sorted((made, held), key=len)
        left = [h for h in many if not any(_apart(h, o) < 0.5 for o in few)]
        at = (left[0].x, left[0].y) if left else None
        return math.inf, at, f"the file has {len(made)} holes, the board {len(held)}"
    if not made:
        return 0.0, None, ""
    cells: dict[tuple[int, int], list[Hole]] = {}
    for h in made:
        cells.setdefault((round((h.x + h.x2) / 2), round((h.y + h.y2) / 2)), []).append(h)
    worst, place = 0.0, None
    for h in held:
        cx, cy = round((h.x + h.x2) / 2), round((h.y + h.y2) / 2)
        near = [(c, o) for i in (-1, 0, 1) for j in (-1, 0, 1)
                for c in [cells.get((cx + i, cy + j), [])] for o in c]  # fmt: skip
        if not near:
            return math.inf, (h.x, h.y), "a hole of the board is not in the file"
        cell, best = min(near, key=lambda n: _apart(h, n[1]))
        cell.remove(best)
        if (d := _apart(h, best)) > worst:
            worst, place = d, (h.x, h.y)
    return worst, place, ""


def _content(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="strict")


def _reason(item: LayerProof) -> str:
    if item.compared == "text only read":
        return "only that it can be read and is the right layer; freppy does not hold its drawing"
    if item.compared in ("copper", "holes", "outline"):
        limit = EDGE_TOLERANCE if item.compared == "outline" else TOLERANCE
        whole = "the whole drawing without its text" if item.text else "the whole drawing"
        return f"{whole}, {limit:g} mm allowed" if item.compared != "holes" else (
            f"place, size and plating of {item.shapes}, {limit:g} mm allowed")  # fmt: skip
    if item.compared == "layer not used":
        return "the board does not use this layer"
    return item.compared


def proof_of(found: list[LayerProof]) -> Proof:
    for item in found:
        plain = item.compared in ("text only read", "turn")
        item.state = "fail" if not item.ok else "not checked" if plain else "pass"
        item.reason = item.reason or _reason(item)
    return Proof(ok=all(i.ok for i in found), layers=found)


def prove(
    design: Design, gerbers: dict[str, Path], drills: dict[str, Path], wanted: list[str]
) -> tuple[Proof, dict[str, Gerber]]:
    """Reads the files back and compares them with the board, layer by layer."""
    found, read = [], {}
    copper = [n for n in wanted if n.endswith(".Cu")]
    # A board with one layer is still a two-layer file for KiCad.
    stack = ["F.Cu", "B.Cu"] if len(copper) == 1 else copper
    for layer in wanted:
        path = gerbers.get(layer)
        kind = "copper" if layer in copper else {"Edge.Cuts": "outline"}.get(
            layer, "text only read" if "Silk" in layer else "openings")  # fmt: skip
        item = LayerProof(layer=layer, file=path.name if path else "", compared=kind, ok=False)
        found.append(item)
        if path is None and kind in ("openings", "text only read"):
            ok, text, bad, _ = (
                _windows(design, layer, Area([])) if kind == "openings" else (True, "", [], [])
            )
            item.compared, item.ok = text if text and ok else "layer not used", ok
            item.refs = sorted({p.ref for p in bad})
            item.problem = "" if ok else text
            continue
        if path is None or not path.is_file():
            item.problem = "the file is missing"
            continue
        try:
            gerber = read_gerber(_content(path))
        except (GerberError, UnicodeDecodeError) as exc:
            item.problem = f"could not be read back: {exc}"
            continue
        read[layer], item.shapes = gerber, len(gerber.blobs)
        item.problem = _says_other(layer, gerber, stack)
        if kind == "copper" or kind == "outline":
            held = held_copper(design, layer) if kind == "copper" else _outline(design)
            made = gerber.area if kind == "copper" else _thin(gerber.area)
            text = _text(gerber, held) if kind == "copper" else []
            if text:
                gerber.text, item.text, known = text, len(text), set(map(id, text))
                made = Area([b for b in made.blobs if id(b) not in known])
            if kind == "outline" and not held.blobs:
                item.problem = item.problem or "the board has no closed outline"
            gap, at, item.step = compare(made, held)
            item.difference = round(gap, 4)
            item.x, item.y = map(float, at) if at else (None, None)
            if kind == "outline" and not item.problem and (end := open_end(made)):
                item.problem, (item.x, item.y) = "the outline is not closed", end
            if gap > (EDGE_TOLERANCE if kind == "outline" else TOLERANCE) and not item.problem:
                item.problem = f"differs from the board by {gap:.3f} mm"
            if text and not item.problem and (beside := _beside(design, layer, text)):
                gap, item.x, item.y = beside
                item.problem = "text drawn in copper " + (
                    f"is only {gap:.3f} mm from other copper" if gap else "touches other copper")  # fmt: skip
            wrong = _misnamed(design, layer, gerber) if kind == "copper" else []
            if wrong and not item.problem:
                pad, said, item.x, item.y = wrong[0]
                item.problem = f"pad {pad} is named {said} in the file"
                item.refs = sorted({w[0].rpartition(".")[0] for w in wrong})
        elif kind == "openings":
            ok, text, bad, partly = _windows(design, layer, gerber.area)
            item.compared = text if ok else kind
            item.partly = sorted({p.ref for p in partly})
            if bad and not item.problem:
                item.refs = sorted({p.ref for p in bad})
                item.x, item.y = bad[0].x, bad[0].y
            item.problem = item.problem or ("" if ok else text)
        item.ok = not item.problem
    held = board_holes(design)
    for kind, plated in (("PTH", True), ("NPTH", False)):
        path, mine = drills.get(kind), [h for h in held if h.plated == plated]
        item = LayerProof(layer=f"{'Plated' if plated else 'Unplated'} holes",
                          file=path.name if path else "", compared="holes", ok=False)  # fmt: skip
        found.append(item)
        if path is None or not path.is_file():
            item.problem = "the file is missing"
            continue
        try:
            made = read_drill(_content(path))
        except (GerberError, UnicodeDecodeError) as exc:
            item.problem = f"could not be read back: {exc}"
            continue
        item.shapes = len(made)
        if any(h.plated != plated for h in made):
            item.problem = "plated and unplated holes are mixed up"
            continue
        gap, at, item.problem = compare_holes(made, mine)
        item.x, item.y = at or (None, None)
        if math.isfinite(gap):
            item.difference = round(gap, 4)
            if gap > TOLERANCE:
                item.problem = f"differs from the board by {gap:.3f} mm"
        item.ok = not item.problem
    return proof_of(found), read
