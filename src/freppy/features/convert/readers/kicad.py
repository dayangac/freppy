from __future__ import annotations

from ....ingest.errors import IngestError
from ....ingest.sexpr import atom, atoms, child, children, parse
from ....parts.kicad import graphic_path, parse_footprint
from ..errors import ConvertError
from ..lands import without_hairs
from ..model import Component, Mark

_LAYERS = {"F.SilkS": "silk", "F.Fab": "fab"}
_DRAWN = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve")
MAX_MARKS = 5000


def name_of(text: str, fallback: str) -> str:
    try:
        root = parse(text)
    except IngestError as e:
        raise ConvertError(str(e)) from None
    if not root or root[0] not in ("footprint", "module"):
        raise ConvertError("the file is not a KiCad footprint")
    found = (atoms(root) or [""])[0].rpartition(":")[2]
    return found or fallback


def convert(name: str, text: str, source: str) -> Component:
    shape = parse_footprint(text, name, source)
    if not shape.pads:
        raise ConvertError(f"{name} has no pads")
    root = parse(text)
    marks = []
    for node in children(root, *_DRAWN):
        layer = _LAYERS.get(atom(node, "layer"))
        if layer is None or len(marks) >= MAX_MARKS:
            continue
        points, closed, pen, _ = graphic_path(node)
        if len(points) > 1:
            marks.append(
                Mark(layer=layer, points=points, width=min(pen or 0.05, 10), closed=closed)
            )
    left = ["texts"] + (["3D model"] if child(root, "model") else [])
    status = [atoms(n)[1] for n in children(root, "property")
              if len(atoms(n)) > 1 and atoms(n)[0] == "Status"]  # fmt: skip
    return Component(
        shape=without_hairs(shape), marks=marks, description=atom(root, "descr")[:300], lost=left,
        unproven=status[0][:300] if status else "",
    )  # fmt: skip
