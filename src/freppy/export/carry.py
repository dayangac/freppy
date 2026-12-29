from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from collections.abc import Iterator

from ..ingest.nets import unescape_net
from ..models import Design
from .footprints import in_model
from .sexpr import Raw, node, nodes
from .source import NEWEST, board_path, board_tree, left_out, version

_SHAPES = {"gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly", "gr_curve"}
_ITEMS = _SHAPES | {"gr_text", "gr_text_box", "gr_bbox", "dimension", "image", "table", "target"}
_SETTINGS = {"title_block", "property", "embedded_fonts", "embedded_files"}
# Written from the model, or read by name below.
_HANDLED = {
    "version", "generator", "generator_version", "general", "paper", "layers", "setup", "net",
    "footprint", "segment", "arc", "via", "zone", "group",
}  # fmt: skip
_USER = re.compile(r"User\.([1-9]|[1-3]\d|4[0-5])")


def layers_of(tree: list) -> Iterator[str]:
    """Every layer an item or its parts are on."""
    for item in tree:
        if isinstance(item, list) and item:
            if item[0] in ("layer", "layers"):
                yield from (str(v) for v in item[1:] if isinstance(v, str))
            else:
                yield from layers_of(item)


def ids_of(tree: list) -> Iterator[str]:
    for item in tree:
        if isinstance(item, list) and item:
            if item[0] == "uuid":
                yield str(item[1])
            else:
                yield from ids_of(item)


def track_key(item: list) -> tuple:
    """What tells one straight track or via from another."""
    if item[0] == "via":
        return "via", *(round(float(v), 4) for v in node(item, "at")[1:3])
    ends = sorted(
        tuple(round(float(v), 4) for v in node(item, name)[1:3]) for name in ("start", "end")
    )
    return "segment", str(node(item, "layer")[1]), *ends


class Carried:
    """What the source board holds beside the things the model describes."""

    def __init__(self, design: Design, copper: list[str], notes: list[str]) -> None:
        self.notes = notes
        self.copper = copper
        self.tree = board_tree(design) or []
        self.ids = set(ids_of(self.tree))
        path = board_path(design)
        if path and not self.tree:
            notes.append(
                f"drawings, text and settings of {path.name} are left out: the file is missing, "
                "damaged, or saved by another KiCad than 8 or 9 (KiCad 11 can convert it)"
            )
        notes += [f"left out, because only newer KiCad knows it: {x}" for x in left_out(design)]
        self._tracks: dict[tuple, list[str]] = defaultdict(list)
        for item in nodes(self.tree, "segment", "via"):
            if found := node(item, "uuid"):
                self._tracks[track_key(item)].append(found[1])

    def track_id(self, item: list) -> str | None:
        """The id a track had in the source, so that groups still hold it."""
        found = self._tracks.get(track_key(item))
        return found.pop(0) if found else None

    def paper(self) -> list | None:
        return copy.deepcopy(node(self.tree, "paper"))

    def layers(self, rows: list[list]) -> list[list]:
        """The layer table, with the source's layer names and its extra user layers."""
        theirs = {str(r[1]): r for r in node(self.tree, "layers") or [] if isinstance(r, list)}
        out = [[*r[:2], *theirs[r[1]][2:]] if r[1] in theirs else r for r in rows]
        have = {r[1] for r in rows}
        for name, row in theirs.items():
            if name not in have and (m := _USER.fullmatch(name)):
                out.append([Raw(str(37 + 2 * int(m[1]))), name, *row[2:]])
        return out

    def setup(self) -> list | None:
        found = copy.deepcopy(node(self.tree, "setup"))
        if not found:
            return None
        stack = node(found, "stackup")
        if stack:
            drawn = {str(r[1]) for r in nodes(stack, "layer") if str(r[1]).endswith(".Cu")}
            if drawn != set(self.copper):
                found.remove(stack)
                self.notes.append("the stackup is left out: the board has other copper layers now")
        plot = node(found, "pcbplotparams")
        if plot and version(self.tree) < NEWEST:
            # Layer numbers changed in KiCad 9, and this node stores them as bits.
            found.remove(plot)
            self.notes.append("plot settings from KiCad 8 are left out")
        return found

    def items(self, nets: dict[str, int], known: set[str]) -> list[list]:
        """Drawings, partial rule areas and board settings, in the source's order."""
        names = {str(i[1]): unescape_net(i[2]) for i in nodes(self.tree, "net") if len(i) > 2}
        out: list[list] = []
        copper: Counter[str] = Counter()
        lost: Counter[str] = Counter()
        gone: set[str] = set()
        areas = 0
        for item in self.tree[1:]:
            if not isinstance(item, list) or not item:
                continue
            kind = str(item[0])
            if kind in _SETTINGS:
                out.append(copy.deepcopy(item))
                continue
            if kind == "zone":
                on = set(layers_of(item))
                if in_model(item) and any(name.endswith(".Cu") for name in on):
                    continue
            elif kind not in _ITEMS:
                if kind not in _HANDLED:
                    lost[kind] += 1
                continue
            on = set(layers_of(item))
            if kind in _SHAPES and "Edge.Cuts" in on:
                continue
            if any(n not in known and n[:2] != "*." and n[:4] != "F&B." for n in on):
                lost[f"{kind} on a layer the board lacks"] += 1
                continue
            item = copy.deepcopy(item)
            gone |= _renumber(item, names, nets)
            if kind == "zone":
                areas += node(item, "keepout") is not None
            elif any(name.endswith(".Cu") for name in on):
                copper[kind] += 1
            out.append(item)
        if copper:
            self.notes.append(
                f"copied from the source, but not seen by our own checks: {_list(copper)} on copper"
            )
        if areas:
            self.notes.append(
                f"copied from the source, but not seen by our own checks: {areas} rule area(s) "
                "that still allow tracks"
            )
        if lost:
            self.notes.append(f"left out of the exported board: {_list(lost)}")
        if gone:
            self.notes.append(f"copied drawings lose nets that are gone: {', '.join(sorted(gone))}")
        return out

    def groups(self, written: set[str]) -> list[list]:
        """Groups with the members that still exist; a group left empty goes too."""
        groups = [copy.deepcopy(g) for g in nodes(self.tree, "group")]
        missing = 0
        while True:
            alive = written | {i for g in groups for i in (node(g, "uuid") or [])[1:]}
            for group in groups:
                if members := node(group, "members"):
                    kept = [m for m in members[1:] if m in alive]
                    missing += len(members) - 1 - len(kept)
                    members[1:] = kept
            full = [g for g in groups if len(node(g, "members") or []) > 1]
            if len(full) == len(groups):
                break
            groups = full
        if missing:
            self.notes.append(f"{missing} group member(s) no longer exist and left their groups")
        return groups


def _list(found: Counter[str]) -> str:
    return ", ".join(f"{count} {kind}" for kind, count in sorted(found.items()))


def _renumber(item: list, names: dict[str, str | None], nets: dict[str, int]) -> set[str]:
    """Point net references at the exported net list. Returns the names that are gone."""
    found = node(item, "net")
    if not found or len(found) < 2:
        return set()
    name = names.get(str(found[1])) or ""
    if name in nets:
        found[1:] = [Raw(str(nets[name]))]
        return set()
    if item[0] == "zone":
        found[1:] = [Raw("0")]
        if label := node(item, "net_name"):
            label[1:] = [""]
    else:
        item.remove(found)
    return {name} if name else set()
