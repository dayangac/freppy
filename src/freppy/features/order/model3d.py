from __future__ import annotations

import json
import struct
from pathlib import Path

from ...export.sexpr import node, nodes
from ...export.spans import parse_spans
from ...ingest import run_kicad_cli
from ...models import Design, Model

DRAWN = ["--include-tracks", "--include-pads", "--include-zones", "--include-silkscreen",
         "--include-soldermask"]  # fmt: skip


class Missing(Model):
    ref: str
    why: str


class ModelInfo(Model):
    shown: list[str]
    missing: list[Missing]
    size: int


def read_nodes(content: bytes) -> list[str]:
    """Names of the parts in a GLB file made by KiCad: the children of its top node."""
    if len(content) < 20 or content[:4] != b"glTF":
        raise ValueError("KiCad wrote no GLB file")
    size = struct.unpack("<I", content[12:16])[0]
    tree = json.loads(content[20 : 20 + size])
    top = tree["nodes"][tree["scenes"][0]["nodes"][0]]

    # KiCad leaves an empty node for a part whose 3D file it could not find.
    def drawn(index: int) -> bool:
        item = tree["nodes"][index]
        return "mesh" in item or any(drawn(i) for i in item.get("children", []))

    names = [tree["nodes"][i].get("name", "") for i in top.get("children", []) if drawn(i)]
    return [n for n in names if n and not n.startswith("=>")]


def _named_models(board: Path) -> dict[str, bool]:
    root = parse_spans(board.read_text(encoding="utf-8"))
    found = {}
    for part in nodes(root, "footprint", "module"):
        refs = [p[2] for p in nodes(part, "property") if len(p) > 2 and str(p[1]) == "Reference"]
        if refs:
            found[str(refs[0])] = node(part, "model") is not None
    return found


def write_model(board: Path, target: Path) -> None:
    run_kicad_cli(["pcb", "export", "glb", "--force", "--subst-models", *DRAWN], board, target)


def about_model(board: Path, model: Path, design: Design) -> ModelInfo:
    content = model.read_bytes()
    shown = set(read_nodes(content))
    named = _named_models(board)
    missing = [
        Missing(ref=p.ref, why="its 3D file was not found" if named.get(p.ref)
                else "its footprint names no 3D model")
        for p in design.parts if p.placement and p.ref not in shown
    ]  # fmt: skip
    return ModelInfo(shown=sorted(shown), missing=missing, size=len(content))
