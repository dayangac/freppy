from __future__ import annotations

import math
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from ..ingest.errors import IngestError
from ..ingest.kicad_cli import app_folder
from ..ingest.sexpr import Sexpr, atom, atoms, child, children, numbers, parse
from ..models import Pad, PartShape
from . import outline as o
from .errors import PartError

MAX_BYTES = 20_000_000
MAX_SIZE = 2000.0
COURTYARD_MARGIN = 0.25

_NAME = re.compile(r"[^/\\:\x00]+")
_GRAPHICS = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve")
_VERSIONS = ("11.0", "10.0", "9.0", "8.0", "7.0", "6.0")
PROJECT = "project"
_project: Path | None = None


def use_project(workspace: Path | None) -> None:
    """Also find the parts that were saved in this workspace, as `project:Name`."""
    global _project
    _project = project_folder(workspace) if workspace else None


def project_folder(workspace: Path) -> Path:
    return Path(workspace).absolute() / ".freppy" / "parts" / f"{PROJECT}.pretty"


def project_files() -> list[Path]:
    if _project is None or not _project.is_dir():
        return []
    return sorted(p for p in _project.glob("*.kicad_mod") if p.is_file() and not p.is_symlink())


def library_dirs() -> list[Path]:
    """Folders that hold `*.pretty` libraries, most specific first."""
    home = Path.home()
    found = [Path(v) for k, v in sorted(os.environ.items(), reverse=True)
             if re.fullmatch(r"(KICAD\d*_FOOTPRINT_DIR|KISYSMOD|FREPPY_FOOTPRINTS)", k) and v]
    if sys.platform == "win32":
        documents = home / "Documents"
        base = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "KiCad"
        system = [base / v / "share/kicad/footprints" for v in _VERSIONS]
    elif sys.platform == "darwin":
        documents = home / "Documents"
        system = [app_folder() / "SharedSupport/footprints"]
    else:
        documents = home / ".local/share"
        system = [
            Path("/usr/share/kicad/footprints"),
            Path("/usr/local/share/kicad/footprints"),
            Path("/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/share/kicad/footprints"),
        ]
    folder = "kicad" if documents.name == "share" else "KiCad"
    found += [documents / folder / v / "footprints" for v in _VERSIONS]
    # User libraries added through the plugin manager sit one level deeper.
    found += [documents / folder / v / "3rdparty/footprints" for v in _VERSIONS]
    return [p for p in dict.fromkeys(found + system) if p.is_dir()]


def find_footprint(library: str, name: str) -> Path | None:
    if not (_NAME.fullmatch(library) and _NAME.fullmatch(name)):
        return None
    for root in library_dirs():
        path = root / f"{library}.pretty" / f"{name}.kicad_mod"
        if path.is_file():
            return path
    if library == PROJECT:
        return next((p for p in project_files() if p.stem == name), None)
    return None


@lru_cache(maxsize=512)
def _load(path: Path, stamp: tuple[int, int], source: str) -> PartShape:
    return parse_footprint(path.read_text(encoding="utf-8", errors="replace"), path.stem, source)


def load_file(path: Path, source: str | None = None) -> PartShape:
    info = path.stat()
    if info.st_size > MAX_BYTES:
        raise PartError(f"{path.name} is too large to be a footprint")
    shape = _load(path, (info.st_mtime_ns, info.st_size), source or str(path))
    return shape.model_copy(deep=True)


def parse_footprint(text: str, name: str, source: str) -> PartShape:
    try:
        root = parse(text)
    except IngestError as e:
        raise PartError(f"{name}: {e}") from None
    if not root or root[0] not in ("footprint", "module"):
        raise PartError(f"{name}: not a KiCad footprint")
    try:
        return _Reader(root, name, source).read()
    except (IndexError, TypeError, OverflowError) as e:
        raise PartError(f"{name}: malformed footprint ({e})") from None


def _point(node: Sexpr | None, name: str) -> o.Point:
    values = numbers(child(node, name)) if node else []
    return (values[0], values[1]) if len(values) > 1 else (0.0, 0.0)


def _points(node: Sexpr) -> o.Loop:
    points: o.Loop = []
    for item in children(child(node, "pts") or [], "xy", "arc"):
        if item[0] == "xy":
            points.append(tuple(numbers(item)[:2]))
        else:
            points += o.arc_points(
                _point(item, "start"), _point(item, "mid"), _point(item, "end")
            )
    return points


def _pen(node: Sexpr) -> float:
    values = numbers(child(node, "width")) or numbers(child(child(node, "stroke") or [], "width"))
    return max(values[0], 0.0) if values else 0.0


def _old_arc(node: Sexpr) -> o.Loop:
    """KiCad 5 and older: `start` is the centre, `end` the first point, plus an angle."""
    centre, first = _point(node, "start"), _point(node, "end")
    angle = math.radians((numbers(child(node, "angle")) or [0.0])[0])
    start = math.atan2(first[1] - centre[1], first[0] - centre[0])
    return o.sweep_points(centre, math.dist(centre, first), start, angle)


def _path(node: Sexpr) -> tuple[o.Loop, bool]:
    """Centre line of a graphic and whether it is closed."""
    kind = node[0].split("_", 1)[1]
    if kind == "line":
        return [_point(node, "start"), _point(node, "end")], False
    if kind == "arc":
        if child(node, "mid") is None:
            return _old_arc(node), False
        return o.arc_points(_point(node, "start"), _point(node, "mid"), _point(node, "end")), False
    if kind == "rect":
        (x1, y1), (x2, y2) = _point(node, "start"), _point(node, "end")
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)], True
    if kind == "circle":
        centre = _point(node, "center")
        return o.circle(centre, math.dist(centre, _point(node, "end"))), True
    if kind == "poly":
        return _points(node), True
    if kind == "curve":
        points = _points(node)
        return (o.bezier(points) if len(points) == 4 else points), False
    return [], False


def graphic_path(node: Sexpr) -> tuple[o.Loop, bool, float, bool]:
    """Centre line of a graphic, whether it is closed, its pen width and whether it is filled."""
    points, closed = _path(node)
    pen = _pen(node)
    fill = atoms(child(node, "fill"))
    return points, closed, pen, closed and bool(fill) and fill[0] in ("yes", "solid")


def _filled(node: Sexpr, pen: float) -> bool:
    fill = atoms(child(node, "fill"))
    if fill:
        return fill[0] in ("yes", "solid")
    return node[0] == "gr_poly" or pen == 0


def _ink(node: Sexpr) -> list[o.Loop]:
    """Copper drawn by one custom pad primitive."""
    pen = _pen(node)
    points, closed = _path(node)
    if len(points) < 2:
        return []
    filled = closed and _filled(node, pen)
    if node[0] == "gr_circle":
        centre = _point(node, "center")
        radius = math.dist(centre, _point(node, "end"))
        if filled:
            return [o.circle(centre, radius + pen / 2)]
        return o.ring(centre, radius, pen) if pen else []
    loops = [points] if filled and len(points) > 2 else []
    if pen:
        loops += o.stroke(points + points[:1] if closed else points, pen)
    return loops


class _Reader:
    def __init__(self, root: Sexpr, name: str, source: str) -> None:
        self.root = root
        self.name = name
        self.source = source
        self.warnings: list[str] = []

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def read(self) -> PartShape:
        pads = [p for n in children(self.root, "pad") if (p := self._pad(n))]
        self._notes(pads)
        named = [n for n in children(self.root, "property") if len(atoms(n)) > 1]
        extra = {atoms(n)[0]: atoms(n)[1] for n in named}
        if status := extra.get("Status"):
            self.warn(status[:300])
        return PartShape(
            name=self.name,
            pads=pads,
            pin_names=self._pin_names(),
            mpn=extra.get("MPN") or None,
            courtyard=self._courtyard(pads),
            source=self.source,
            warnings=self.warnings,
        )

    def _pin_names(self) -> dict[str, str]:
        names = {}
        for node in children(self.root, "pad"):
            number, name = (atoms(node) + [""])[0], atom(node, "pinfunction")
            if number and name:
                names.setdefault(number, name)
        return names

    def _pad(self, node: Sexpr) -> Pad | None:
        number, kind, shape = (atoms(node) + ["", "", ""])[:3]
        label = f"pad {number or '(unnamed)'}"
        size = numbers(child(node, "size"))
        at = numbers(child(node, "at"))
        if len(size) < 2 or len(at) < 2:
            raise PartError(f"{self.name}: {label} has no size or position")
        width, height = size[:2]
        values = [*size[:2], *at[:3]]
        if not all(math.isfinite(v) and abs(v) < MAX_SIZE for v in values) or min(size[:2]) < 0:
            raise PartError(f"{self.name}: {label} has an impossible size or position")
        angle = at[2] if len(at) > 2 else 0.0
        layers = atoms(child(node, "layers")) or atoms(child(node, "layer"))

        drill_node = child(node, "drill")
        holes = numbers(drill_node)
        offset = _point(drill_node, "offset")
        through = kind in ("thru_hole", "np_thru_hole")
        if holes and not through:
            self.warn(f"{label}: drill ignored on a surface pad")
        if through and (not holes or holes[0] <= 0):
            raise PartError(f"{self.name}: {label} has a hole without a size")
        if width <= 0 or height <= 0:
            self.warn(f"{label}: dropped, it has no area")
            return None
        dx, dy = o.turn(*offset, angle)
        pad = Pad(
            ref="",
            number=number,
            x=round(at[0] + dx, 6),
            y=round(at[1] + dy, 6),
            width=width,
            height=height,
            rotation=angle % 360,
            shape=shape,
            layers=layers,
            plated=kind != "np_thru_hole",
        )
        if through:
            pad.drill = holes[0]
            if len(holes) > 1 and holes[1] != holes[0]:
                pad.drill_height = holes[1]
            pad.drill_offset = (-offset[0] + 0.0, -offset[1] + 0.0)
        self._outline(pad, node, label)
        if child(node, "padstack"):
            self.warn(f"{label}: per-layer pad shapes reduced to the front shape")
        return pad

    def _outline(self, pad: Pad, node: Sexpr, label: str) -> None:
        short = min(pad.width, pad.height)
        if pad.shape == "circle":
            pad.height = pad.width
            pad.corner = pad.width / 2
        elif pad.shape == "oval":
            pad.corner = short / 2
        elif pad.shape == "roundrect":
            ratio = (numbers(child(node, "roundrect_rratio")) or [0.0])[0]
            pad.corner = round(short * min(max(ratio, 0.0), 0.5), 6)
            cut = (numbers(child(node, "chamfer_ratio")) or [0.0])[0]
            corners = set(atoms(child(node, "chamfer")))
            # A listed corner stays square even when the ratio is zero.
            if corners:
                pad.polygons = [
                    o.chamfered_rect(pad.width, pad.height, pad.corner, short * cut, corners)
                ]
        elif pad.shape == "trapezoid":
            delta = numbers(child(node, "rect_delta"))
            if len(delta) > 1 and any(delta):
                pad.polygons = [o.trapezoid(pad.width, pad.height, *delta[:2])]
        elif pad.shape == "custom":
            anchor = atom(child(node, "options") or [], "anchor", "rect")
            if anchor == "circle":
                pad.height = pad.width
                pad.corner = pad.width / 2
            pad.polygons = [o.rounded_rect(pad.width, pad.height, pad.corner)]
            for item in child(node, "primitives") or []:
                if not isinstance(item, list) or not item[0].startswith("gr_"):
                    continue
                if item[0] in ("gr_text", "gr_text_box", "gr_bbox"):
                    self.warn(f"{label}: {item[0]} left out of the copper")
                    continue
                pad.polygons += _ink(item)
        elif pad.shape != "rect":
            self.warn(f"{label}: unknown shape {pad.shape[:40]!r} treated as a rectangle")
            pad.shape = "rect"

    def _courtyard(self, pads: list[Pad]) -> o.Loop:
        for layer in ("F.CrtYd", "B.CrtYd"):
            paths, loops = [], []
            for node in children(self.root, *_GRAPHICS):
                if layer in (atoms(child(node, "layer")) + atoms(child(node, "layers"))):
                    points, closed = _path(node)
                    (loops if closed else paths).append(points)
            if not paths and not loops:
                continue
            joined, open_ends = _join(paths)
            loops = [p for p in loops + joined if len(p) > 2]
            if not open_ends and len(loops) == 1:
                return loops[0]
            points = o.hull([p for part in loops + open_ends for p in part])
            if len(points) > 2:
                self.warn(
                    "courtyard outline is not closed, its convex hull is used"
                    if open_ends
                    else "courtyard has several outlines, their convex hull is used"
                )
                return points
        if not pads:
            return []
        self.warn(f"no courtyard, pad extent plus {COURTYARD_MARGIN} mm is used")
        return pad_extent(pads, COURTYARD_MARGIN)

    def _notes(self, pads: list[Pad]) -> None:
        copper = [
            n for n in children(self.root, *_GRAPHICS)
            if any(a.endswith(".Cu") for a in atoms(child(n, "layer")) + atoms(child(n, "layers")))
        ]
        if copper:
            self.warn(f"{len(copper)} copper drawings outside pads are not converted")
        edges = [
            n for n in children(self.root, *_GRAPHICS) if atom(n, "layer") == "Edge.Cuts"
        ]
        if edges:
            self.warn(f"{len(edges)} board outline drawings are not converted")
        zones = list(children(self.root, "zone"))
        if zones:
            self.warn(f"{len(zones)} zones or keep-out areas are not converted")
        if any("pad_prop_castellated" in atoms(p) for n in children(self.root, "pad")
               for p in children(n, "property")):
            self.warn("castellated pads: their hole centres must sit on the board edge")
        if not pads:
            self.warn("footprint has no pads")


def _join(paths: list[o.Loop]) -> tuple[list[o.Loop], list[o.Loop]]:
    """Chain open paths into loops. Returns closed loops and what stayed open."""
    left = [p for p in paths if len(p) > 1]
    closed, still_open = [], []
    while left:
        chain = left.pop()
        while math.dist(chain[0], chain[-1]) > 0.01 or len(chain) < 3:
            for i, p in enumerate(left):
                if math.dist(chain[-1], p[0]) <= 0.01:
                    chain = chain + p[1:]
                elif math.dist(chain[-1], p[-1]) <= 0.01:
                    chain = chain + p[-2::-1]
                elif math.dist(chain[0], p[-1]) <= 0.01:
                    chain = p[:-1] + chain
                elif math.dist(chain[0], p[0]) <= 0.01:
                    chain = p[:0:-1] + chain
                else:
                    continue
                del left[i]
                break
            else:
                break
        if len(chain) > 3 and math.dist(chain[0], chain[-1]) <= 0.01:
            closed.append(chain[:-1])
        else:
            still_open.append(chain)
    return closed, still_open


def pad_loops(pad: Pad) -> list[o.Loop]:
    """Outline of a pad in its part's frame."""
    loops = pad.polygons or [o.rounded_rect(pad.width, pad.height, pad.corner)]
    return [
        [(pad.x + dx, pad.y + dy) for dx, dy in (o.turn(x, y, pad.rotation) for x, y in loop)]
        for loop in loops
    ]


def pad_extent(pads: list[Pad], margin: float) -> o.Loop:
    x0, y0, x1, y1 = o.box([p for pad in pads for loop in pad_loops(pad) for p in loop])
    a, b, c, d = (round(v, 6) for v in (x0 - margin, y0 - margin, x1 + margin, y1 + margin))
    return [(a, b), (c, b), (c, d), (a, d)]
