from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from ..ingest.sexpr import atom, child, children, parse

DRAWN = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve", "fp_text",
         "fp_text_box", "property")  # fmt: skip
# The board compares these elsewhere, or KiCad writes them anew each time.
KNOWN = {"footprint", "net", "segment", "arc", "via", "zone", "version", "generator",
         "generator_version", "general", "paper", "layers", "setup", "embedded_fonts"}  # fmt: skip


def _hidden(item: list) -> bool:
    return "hide" in item or atom(item, "hide") == "yes"


def _contents(path: Path) -> Iterator[tuple[str, str, str]]:
    tree = parse(path.read_text(encoding="utf-8"))
    for item in tree[1:]:
        if not isinstance(item, list) or not item or item[0] in KNOWN:
            continue
        # The outline is drawn anew, often with other shapes, and DRC checks it.
        if (layer := atom(item, "layer")) != "Edge.Cuts":
            yield "", item[0], layer
    for footprint in children(tree, "footprint"):
        ref = next((p[2] for p in children(footprint, "property") if p[1] == "Reference"), "?")
        for item in children(footprint, *DRAWN):
            if child(item, "layer") and not _hidden(item):
                yield ref, "drawing or text", atom(item, "layer")


def losses(source: Path, made: Path) -> list[str]:
    """What the board `made` lacks of the drawings and texts in `source`, in words."""
    gone = Counter(_contents(source)) - Counter(_contents(made))
    out = []
    for (ref, kind, layer), n in sorted(gone.items()):
        name = kind.replace("_", " ")
        if n > 1:
            name = "drawings or texts" if ref else f"{name}s"
        out.append(f"{n} {name}{f' of {ref}' if ref else ''}{f' on {layer}' if layer else ''}")
    return out
