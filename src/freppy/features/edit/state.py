from __future__ import annotations

from dataclasses import dataclass, field, replace

from ...models import Copper, Design, Finding, Net, Pad, Part, Placement, Track, Via, Zone
from .frames import Frame, Yard, frames_of
from .ops import Change

KINDS = {
    "parts": Part, "nets": Net, "pads": Pad, "tracks": Track, "vias": Via, "zones": Zone,
    "copper": Copper,
}  # fmt: skip


@dataclass(frozen=True)
class State:
    """The board between two operations. Nothing in it is ever changed in place.

    `open` holds nets that the user wants without tracks. `poured` says that the board should
    have copper areas, even if none fits right now. `stale` says that the saved fills of the
    areas are older than the copper around them. `kicad` holds the new errors that KiCad's DRC
    found when it filled them last.
    """

    design: Design
    frames: dict[str, Frame] = field(compare=False)
    locked: frozenset[str] = frozenset()
    open: frozenset[str] = frozenset()
    poured: bool = False
    stale: bool = False
    kicad: tuple[Finding, ...] = ()

    @property
    def board(self):
        return self.design.board

    def place(self, ref: str) -> Placement:
        return self.design.part(ref).placement

    def with_board(self, **changes) -> State:
        board = self.board.model_copy(update=changes)
        return replace(self, design=self.design.model_copy(update={"board": board}))

    def moved(self, to: dict[str, Placement]) -> State:
        """The parts at new places, with their pads, own copper and text; no track changes."""
        pads = {ref: iter(self.frames[ref].pads_at(at)) for ref, at in to.items()}
        drawn = {ref: iter(self.frames[ref].copper_at(at)) for ref, at in to.items()}
        board = self.board.model_copy(update={
            "pads": [next(pads[p.ref]) if p.ref in to else p for p in self.board.pads],
            "copper": [next(drawn[c.ref]) if c.ref in to else c for c in self.board.copper],
        })  # fmt: skip
        parts = [
            p.model_copy(update={
                "placement": to[p.ref], "label": self.frames[p.ref].label_at(to[p.ref]),
                "marks": self.frames[p.ref].marks_at(to[p.ref]),
            })
            if p.ref in to else p
            for p in self.design.parts
        ]  # fmt: skip
        return replace(self, design=self.design.model_copy(update={"parts": parts, "board": board}))

    def without(self, refs: set[str]) -> State:
        board = self.board.model_copy(update={
            "pads": [p for p in self.board.pads if p.ref not in refs],
            "copper": [c for c in self.board.copper if c.ref not in refs],
        })  # fmt: skip
        nets = [
            n.model_copy(update={"nodes": [x for x in n.nodes if x.ref not in refs]})
            if any(x.ref in refs for x in n.nodes) else n
            for n in self.design.nets
        ]  # fmt: skip
        parts = [p for p in self.design.parts if p.ref not in refs]
        design = self.design.model_copy(update={"parts": parts, "nets": nets, "board": board})
        frames = {k: f for k, f in self.frames.items() if k not in refs}
        return replace(self, design=design, frames=frames, locked=self.locked - refs)

    def extended(self, yard: Yard) -> State:
        """With frames for the parts that have none yet."""
        new = {p.ref for p in self.design.parts if p.placement and p.ref} - self.frames.keys()
        if not new:
            return self
        return replace(self, frames=self.frames | frames_of(self.design, yard, new))


def _items(state: State, name: str) -> list:
    return getattr(state.design if name in ("parts", "nets") else state.board, name)


def _splice(old: list, new: list) -> list | None:
    if len(old) == len(new) and all(a is b for a, b in zip(old, new, strict=True)):
        return None
    index = {id(item): i for i, item in enumerate(old)}
    out: list = []
    for item in new:
        i = index.get(id(item))
        if i is None:
            out.append(item.model_dump(mode="json"))
        elif out and isinstance(out[-1], list) and out[-1][1] == i:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1])
    return out


def difference(old: State, new: State) -> Change:
    found = {name: _splice(_items(old, name), _items(new, name)) for name in KINDS}
    if new.board.outline != old.board.outline:
        found["outline"] = new.board.outline
    for name in ("locked", "open"):
        if getattr(new, name) != getattr(old, name):
            found[name] = sorted(getattr(new, name))
    for name in ("poured", "stale"):
        if getattr(new, name) != getattr(old, name):
            found[name] = getattr(new, name)
    if new.kicad != old.kicad:
        found["kicad"] = [f.model_dump(mode="json") for f in new.kicad]
    return Change.model_validate({k: v for k, v in found.items() if v is not None})


def apply(old: State, change: Change, yard: Yard) -> State:
    """The state after a saved change; exactly what the operation made the first time."""
    lists: dict[str, list] = {}
    for name, kind in KINDS.items():
        splice = getattr(change, name)
        if splice is None:
            continue
        have, made = _items(old, name), []
        for item in splice:
            if isinstance(item, dict):
                made.append(kind.model_validate(item))
            else:
                a, b = item
                if not 0 <= a < b <= len(have):
                    raise ValueError(f"the journal does not fit this board: {name} {a} to {b}")
                made += have[a:b]
        lists[name] = made
    board = {k: v for k, v in lists.items() if k not in ("parts", "nets")}
    if change.outline is not None:
        board["outline"] = change.outline
    top = {k: v for k, v in lists.items() if k in ("parts", "nets")}
    design = old.design.model_copy(
        update=top | ({"board": old.board.model_copy(update=board)} if board else {})
    )
    refs = {p.ref for p in design.parts}
    new = replace(old, design=design, frames={k: f for k, f in old.frames.items() if k in refs})
    if change.locked is not None:
        new = replace(new, locked=frozenset(change.locked))
    if change.open is not None:
        new = replace(new, open=frozenset(change.open))
    if change.poured is not None:
        new = replace(new, poured=change.poured)
    if change.stale is not None:
        # A later step may have been marked as stale after KiCad judged the one before it.
        new = replace(new, stale=change.stale, kicad=() if change.stale else new.kicad)
    if change.kicad is not None:
        new = replace(new, kicad=tuple(Finding.model_validate(f) for f in change.kicad))
    return new.extended(yard)

