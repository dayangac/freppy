from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

from ...models import Board, Copper, Design, Part, Track, Via, Zone
from . import shapes
from .match import (
    NEAR,
    TURN,
    base_ref,
    is_auto,
    match_nets,
    match_parts,
    names,
    same_place,
    shift_of,
    turned,
)
from .model import Change, Comparison, Marks, PinMove
from .settings import Settings, default_severity

_FIELDS = {
    "value": "value",
    "footprint": "footprint",
    "mpn": "part number",
    "datasheet": "datasheet",
}
_OUT_OF_DATE = "not on the board"


def mm(value: float) -> str:
    return f"{round(value, 3) + 0.0:g} mm"


def _long(tracks: Iterable[Track]) -> str:
    length = shapes.length_of(tracks)
    return f"{length:.1f} mm" if length >= 0.1 else "less than 0.1 mm"


class _Comparer:
    def __init__(self, a: Design, b: Design, old: Settings, new: Settings) -> None:
        self.shift = shift_of(a, b)
        self.a, self.b = a, b
        self.old, self.new = old, new
        self.parts = match_parts(a, b, old.ids, new.ids, self.shift)
        self.nets = match_nets(a, b, self.parts)
        self.ref_a, self.ref_b = {p.ref: p for p in a.parts}, {p.ref: p for p in b.parts}
        self.board_a = shapes.moved_board(a.board, self.shift) if a.board else None
        self.board_b = b.board
        self.marks_a = shapes.part_marks(self.board_a) if self.board_a else {}
        self.marks_b = shapes.part_marks(self.board_b) if self.board_b else {}
        self.changes: list[Change] = []
        # Parts whose own copper is explained by a change of the part.
        self.touched: set[str] = set()

    def add(self, kind: str, what: list[str], name: str, **more: Any) -> None:
        key = "\x1f".join(
            [kind, *sorted(what), name, more.get("was") or "", more.get("layer") or ""]
        )
        base = f"{kind}-{hashlib.sha256(key.encode()).hexdigest()[:10]}"
        taken = {c.id for c in self.changes}
        id_, n = base, 1
        while id_ in taken:
            n += 1
            id_ = f"{base}-{n}"
        more.setdefault("box", shapes.box_of([*more.get("old", []), *more.get("new", [])]))
        self.changes.append(Change(id=id_, kind=kind, what=what, name=name, **more))

    def net(self, name: str | None) -> str | None:
        """The new name of an old net."""
        if name is None or name in self.nets:
            return self.nets.get(name)
        # Another net may have taken over the name of one that is gone.
        return f"old {name}" if name in self.nets.values() else name

    def run(self) -> list[Change]:
        if any(self.shift):
            dx, dy = self.shift
            self.add("board", ["moved"], "Whole board", lines=[f"moved by {mm(dx)}, {mm(dy)}"])
        self.compare_parts()
        self.compare_nets()
        if self.board_a and self.board_b:
            self.compare_tracks()
            self.compare_vias()
            self.compare_zones()
            self.compare_drawn()
            self.compare_edge()
        elif self.board_a or self.board_b:
            self.add("board", ["added" if self.board_b else "removed"], "Board layout")
        self.compare_rules()
        return self.changes

    # Parts

    def compare_parts(self) -> None:
        for part in self.a.parts:
            other = self.parts.get(part.ref)
            if other is None:
                self._single(part, "removed")
            else:
                self._part(part, self.ref_b[other])
        kept = set(self.parts.values())
        for part in self.b.parts:
            if part.ref not in kept:
                self._single(part, "added")

    def _single(self, part: Part, what: str) -> None:
        self.touched.add(part.ref)
        marks = (self.marks_a if what == "removed" else self.marks_b).get(part.ref)
        side = "old" if what == "removed" else "new"
        nets = list(dict.fromkeys(p.net for p in part.pins if p.net))
        kind = ", ".join(x for x in (part.value, (part.footprint or "").split(":")[-1]) if x)
        lines = [kind] if kind else []
        if nets:
            lines.append(f"{'was on' if what == 'removed' else 'on'} {names(nets)}")
        self.add(
            "part", [what], part.ref, lines=lines, refs=[part.ref], nets=nets,
            **{side: [marks] if marks else []},
        )  # fmt: skip

    def _part(self, a: Part, b: Part) -> None:
        what, lines = [], []
        refs = (set(self.ref_a), set(self.ref_b))
        if base_ref(a.ref, refs[0]) != base_ref(b.ref, refs[1]):
            what.append("renamed")
            lines.append(f"{a.ref} is now {b.ref}")
        p, q = a.placement, b.placement
        if p and q:
            if not same_place(a, b, self.shift):
                far = math.hypot(p.x + self.shift[0] - q.x, p.y + self.shift[1] - q.y)
                if far > NEAR:
                    what.append("moved")
                    lines.append(f"moved {mm(far)}")
            if p.side != q.side:
                what.append("flipped")
                lines.append(f"now on the {q.side} side")
            elif abs(by := turned(p.rotation, q.rotation)) > TURN:
                what.append("turned")
                lines.append(f"turned by {round(by, 2):g}°, now at {round(q.rotation, 2):g}°")
        elif self.a.board and self.b.board and (p or q):
            what.append("placed" if q else "unplaced")
            lines.append("now on the board" if q else f"now {_OUT_OF_DATE}")
        changed = [
            (word, getattr(a, name), getattr(b, name))
            for name, word in _FIELDS.items()
            if (getattr(a, name) or "") != (getattr(b, name) or "")
        ]
        changed += [
            (key, a.fields.get(key), b.fields.get(key))
            for key in dict.fromkeys([*a.fields, *b.fields])
            if (a.fields.get(key) or "") != (b.fields.get(key) or "")
            # KiCad copies these from its libraries.
            and not key.startswith("ki_")
            # The part number and datasheet are read from these fields and shown already.
            and (a.fields.get(key), b.fields.get(key)) not in {(x[1], x[2]) for x in changed}
        ]
        if not any(word in ("value", "footprint") for word, _, _ in changed):
            texts = self.old.placed.get(a.ref), self.new.placed.get(b.ref)
            if all(texts):
                changed += [
                    (f"{word} on the board", old, new)
                    for word, old, new in zip(("value", "footprint"), *texts, strict=True)
                    if old != new
                ]
        lines += [f"{word}: {old or 'none'}, now {new or 'none'}" for word, old, new in changed]
        if a.dnp != b.dnp:
            changed.append(("fitted", "", ""))
            lines.append("no longer fitted" if b.dnp else "fitted again")
        if self.board_a and self.board_b and p and q and self._pads_differ(a, b):
            changed.append(("pads", "", ""))
            lines.append("other pads in the footprint")
        if changed:
            what.append("changed")
        if not what:
            return
        if set(what) - {"renamed"}:
            self.touched |= {a.ref, b.ref}
        first = next(((o, n) for _, o, n in changed if o or n), (None, None))
        self.add(
            "part", what, b.ref, was=a.ref if a.ref != b.ref else None, lines=lines,
            before=first[0] or None, after=first[1] or None, refs=[b.ref],
            old=[m] if (m := self.marks_a.get(a.ref)) else [],
            new=[m] if (m := self.marks_b.get(b.ref)) else [],
        )  # fmt: skip

    def _pads_differ(self, a: Part, b: Part) -> bool:
        if not hasattr(self, "_pads"):
            self._pads = tuple(defaultdict(list) for _ in range(2))
            for found, board in zip(self._pads, (self.a.board, self.b.board), strict=True):
                for pad in board.pads:
                    found[pad.ref].append(pad)
        layers = set(self.a.board.layers) & set(self.b.board.layers)
        return shapes.pads_differ(self._pads[0][a.ref], a, self._pads[1][b.ref], b, layers)

    # Nets

    def compare_nets(self) -> None:
        moves = self._pin_moves()
        by_net: dict[str, list[PinMove]] = defaultdict(list)
        for move in moves:
            by_net[move.after or f"\0{move.before}"].append(move)
        for old, new in self.nets.items():
            if old != new and not (is_auto(old) and is_auto(new)):
                self.add(
                    "net", ["renamed"], new, was=old, lines=[f"{old} is now {new}"], nets=[new],
                    box=self._net_box(new),
                )  # fmt: skip
        for net, pins in by_net.items():
            gone = net.startswith("\0")
            shown = net[1:] if gone else net
            refs = list(dict.fromkeys(p.ref for p in pins))
            marks = self._pin_marks({(p.ref, p.pin) for p in pins})
            self.add(
                "net", ["rewired"], self.net(shown) if gone else shown,
                lines=[_move_line(p) for p in pins], pins=pins, refs=refs,
                nets=list(dict.fromkeys(n for p in pins for n in (p.after, self.net(p.before)) if n)),
                new=[marks] if marks.polygons else [],
            )  # fmt: skip

    def _pin_moves(self) -> list[PinMove]:
        found, done = [], set()
        for ref, other in self.parts.items():
            old = {p.number: p.net for p in self.ref_a[ref].pins}
            new = {p.number: p.net for p in self.ref_b[other].pins}
            for pin in [n for n in old if n in new]:
                if self.net(old[pin]) != new[pin]:
                    done.add((other, pin))
                    found.append(PinMove(ref=other, pin=pin, before=old[pin], after=new[pin]))
        if self.a.board and self.b.board:
            old, new = (self._board_pins(d.board) for d in (self.a, self.b))
            for (ref, pin), nets in old.items():
                other = self.parts.get(ref)
                now = new.get((other, pin))
                if other is None or now is None or (other, pin) in done:
                    continue
                if {self.net(n) for n in nets} != now:
                    before, after = (names(sorted(filter(None, x))) or None for x in (nets, now))
                    found.append(
                        PinMove(ref=other, pin=pin, before=before, after=after, on="board")
                    )
        return found

    @staticmethod
    def _board_pins(board: Board) -> dict[tuple[str, str], set[str | None]]:
        found: dict[tuple[str, str], set[str | None]] = defaultdict(set)
        for pad in board.pads:
            if pad.number:
                invented = (pad.net or "").startswith("unconnected-(")
                found[pad.ref, pad.number].add(None if invented else pad.net)
        return found

    def _pin_marks(self, pins: set[tuple[str, str]]) -> Marks:
        board = self.board_b
        pads = [p for p in board.pads if (p.ref, p.number) in pins] if board else []
        return Marks(polygons=[loop for p in pads for loop in shapes.pad_loop(p)])

    def _net_box(self, net: str):
        pads = [p for p in self.board_b.pads if p.net == net] if self.board_b else []
        return shapes.box_of([Marks(polygons=[x for p in pads for x in shapes.pad_loop(p)])])

    # Copper

    def compare_tracks(self) -> None:
        old = [t.model_copy(update={"net": self.net(t.net)}) for t in self.board_a.tracks]
        new = self.board_b.tracks
        gone, come = shapes.uncovered(old, new), shapes.uncovered(new, old)
        gone, come = self._same_lines(gone, come)
        groups: dict[tuple, tuple[list[Track], list[Track]]] = defaultdict(lambda: ([], []))
        for side, tracks in enumerate((gone, come)):
            for t in tracks:
                groups[t.net or "", t.layer][side].append(t)
        for (net, layer), (lost, made) in groups.items():
            what = [w for w, x in (("removed", lost), ("added", made)) if x]
            lines = [
                f"{_long(x)} of track {word}"
                for x, word in ((lost, "removed"), (made, "added"))
                if x
            ]
            self.add(
                "copper", what, net or "no net", layer=layer, lines=lines,
                nets=[net] if net else [], old=shapes.track_marks(lost),
                new=shapes.track_marks(made),
            )  # fmt: skip

    def _same_lines(self, gone: list[Track], come: list[Track]):
        """Report tracks that stayed in place with another width or net, and return the rest."""
        free: dict[tuple, list[Track]] = defaultdict(list)
        for t in come:
            free[shapes.line_key(t)].append(t)
        rest, groups = [], defaultdict(lambda: ([], []))
        for t in gone:
            twins = free[shapes.line_key(t)]
            if not twins:
                rest.append(t)
                continue
            twin = next((x for x in twins if x.net == t.net), twins[0])
            twins.remove(twin)
            what = "net" if twin.net != t.net else "width"
            key = what, t.layer, t.net or "no net", twin.net or "no net"
            sizes = (0, 0) if what == "net" else (t.width, twin.width)
            for tracks, x in zip(groups[*key, *sizes], (t, twin), strict=True):
                tracks.append(x)
        for (what, layer, was, net, w1, w2), (lost, made) in groups.items():
            length = _long(made)
            line = f"{length} of track, {mm(w1)} wide, now {mm(w2)}"
            if what == "net":
                line = f"{length} of track was on {was}"
            self.add(
                "copper", [what], net, layer=layer, lines=[line],
                before=was if what == "net" else mm(w1), after=net if what == "net" else mm(w2),
                nets=[n for n in {was, net} if n != "no net"],
                old=shapes.track_marks(lost), new=shapes.track_marks(made),
            )  # fmt: skip
        return rest, [t for tracks in free.values() for t in tracks]

    def compare_vias(self) -> None:
        def where(v: Via) -> tuple:
            return shapes.step(v.x), shapes.step(v.y)

        def full(v: Via) -> tuple:
            layers = tuple(v.layers)
            return where(v), v.net or "", shapes.step(v.size), shapes.step(v.drill), layers

        old = [v.model_copy(update={"net": self.net(v.net)}) for v in self.board_a.vias]
        gone, come = _rest(old, self.board_b.vias, full)
        free: dict[tuple, list[Via]] = defaultdict(list)
        for v in come:
            free[where(v)].append(v)
        groups: dict[tuple, tuple[list[Via], list[Via]]] = defaultdict(lambda: ([], []))
        for v in gone:
            if twins := free[where(v)]:
                twin = twins.pop()
                same_net = v.net == twin.net
                line = (
                    f"{mm(v.size)} with a {mm(v.drill)} hole, now {mm(twin.size)} with {mm(twin.drill)}"
                    if same_net
                    else f"was on {v.net or 'no net'}"
                )
                if same_net and (v.size, v.drill) == (twin.size, twin.drill):
                    line = "joins other layers"
                pair = groups["changed" if same_net else "net", twin.net or "", line]
                pair[0].append(v)
                pair[1].append(twin)
            else:
                groups["removed", v.net or "", ""][0].append(v)
        for v in (v for vias in free.values() for v in vias):
            groups["added", v.net or "", ""][1].append(v)
        for (what, net, line), (lost, made) in groups.items():
            n = len(made or lost)
            count = f"{n} via{'' if n == 1 else 's'}"
            self.add(
                "copper", ["via", what], net or "no net",
                lines=[f"{count} {line or what}" if what != "changed" else f"{count}, {line}"],
                nets=[net] if net else [],
                old=_discs(lost), new=_discs(made),
            )  # fmt: skip

    def compare_zones(self) -> None:
        olds, news = (
            list(zip(board.zones, _zone_settings(board, known), strict=True))
            for board, known in ((self.board_a, self.old), (self.board_b, self.new))
        )
        olds = [(z.model_copy(update={"net": self.net(z.net)}), s) for z, s in olds]
        olds = [x for x in olds if x[1] is None or x[1].ref not in self.touched]
        news = [x for x in news if x[1] is None or x[1].ref not in self.touched]
        pairs = []
        for fits in (_same_zone, _near_zone):
            for x in list(olds):
                rated = [(r, i) for i, y in enumerate(news) if (r := fits(x, y))]
                if rated:
                    pairs.append((x, news.pop(max(rated)[1])))
                    olds.remove(x)
        for (z, s), (w, t) in pairs:
            self._zone(z, s, w, t)
        for (z, _), what in [(x, "removed") for x in olds] + [(x, "added") for x in news]:
            mark = [Marks(layer=layer, polygons=[z.polygon]) for layer in z.layers]
            side = {"old" if what == "removed" else "new": mark}
            self.add(
                "copper", ["zone", what], _zone_name(z), layer=names(z.layers),
                lines=[f"{'keep-out area' if z.keepout else 'zone'} {what}"],
                nets=[z.net] if z.net else [], **side,
            )  # fmt: skip

    def _zone(self, z: Zone, s, w: Zone, t) -> None:
        lines = []
        if not shapes.alike(z.polygon, w.polygon):
            lines.append("other outline")
        if z.net != w.net:
            lines.append(f"was on {z.net or 'no net'}")
        if set(z.layers) != set(w.layers):
            lines.append(f"was on {names(z.layers)}, now on {names(w.layers)}")
        if z.solid != w.solid:
            lines.append("pads now joined " + ("solidly" if w.solid else "with spokes"))
        if s and t:
            lines += [
                f"{key.replace('_', ' ')}: {s.values.get(key) or 'none'}, now {value or 'none'}"
                for key, value in t.values.items()
                if s.values.get(key) != value
            ]
        if lines:
            self.add(
                "copper", ["zone", "changed"], _zone_name(w), layer=names(w.layers), lines=lines,
                nets=[w.net] if w.net else [],
                old=[Marks(layer=n, polygons=[z.polygon]) for n in z.layers],
                new=[Marks(layer=n, polygons=[w.polygon]) for n in w.layers],
            )  # fmt: skip

    def compare_drawn(self) -> None:
        """Copper drawn as a graphic, on its own or in a footprint that stayed as it was."""
        still = {a: b for a, b in self.parts.items() if a not in self.touched}
        old = [
            c.model_copy(update={"net": self.net(c.net), "ref": still.get(c.ref, "")})
            for c in self.board_a.copper
            if not c.ref or c.ref in still
        ]
        kept = set(still.values())
        new = [c for c in self.board_b.copper if not c.ref or c.ref in kept]
        groups: dict[tuple, tuple[list[Copper], list[Copper]]] = defaultdict(lambda: ([], []))
        for side, items in enumerate((old, new)):
            for c in items:
                groups[c.ref, c.net or "", c.layer][side].append(c)
        for (ref, net, layer), (lost, made) in groups.items():
            gone, come = shapes.without_twins([c.polygon for c in lost], [c.polygon for c in made])
            if not gone and not come:
                continue
            what = [w for w, x in (("removed", gone), ("added", come)) if x]
            lines = [
                f"{len(x)} drawn shapes {w}" for w, x in (("removed", gone), ("added", come)) if x
            ]
            self.add(
                "copper", ["drawing", *what], net or ref or "no net", layer=layer, lines=lines,
                nets=[net] if net else [], refs=[ref] if ref else [],
                old=[Marks(layer=layer, polygons=gone)] if gone else [],
                new=[Marks(layer=layer, polygons=come)] if come else [],
            )  # fmt: skip

    # Edge, layers and rules

    def compare_edge(self) -> None:
        a, b = self.board_a, self.board_b
        gone, come = shapes.without_twins(a.outline, b.outline)
        if gone or come:
            sizes = [_size(board.outline) for board in (a, b)]
            lines = [f"{sizes[0]}, now {sizes[1]}"] if sizes[0] != sizes[1] else []
            holes = len(b.outline) - len(a.outline)
            if holes:
                n = abs(holes)
                word = "more" if holes > 0 else "fewer"
                lines.append(f"{n} {word} closed line{'' if n == 1 else 's'}, such as cut-outs")
            self.add(
                "edge", ["changed"], "Board edge", lines=lines or ["other shape, same size"],
                before=sizes[0], after=sizes[1],
                old=[Marks(polygons=gone)] if gone else [],
                new=[Marks(polygons=come)] if come else [],
            )  # fmt: skip
        if a.layers != b.layers:
            self.add(
                "board", ["layers"], "Copper layers", before=names(a.layers, 40),
                after=names(b.layers, 40), lines=[f"{len(a.layers)}, now {len(b.layers)}"],
            )  # fmt: skip
        if abs(a.thickness - b.thickness) > NEAR:
            line = f"{mm(a.thickness)}, now {mm(b.thickness)}"
            self.add(
                "board", ["thickness"], "Board thickness", before=mm(a.thickness),
                after=mm(b.thickness), lines=[line],
            )  # fmt: skip

    def compare_rules(self) -> None:
        if not (self.old.known and self.new.known):
            return
        for key in dict.fromkeys([*self.old.rules, *self.new.rules]):
            old, new = self.old.rules.get(key), self.new.rules.get(key)
            if "severity " in key:
                # A newer KiCad adds its new checks to the file without a choice by the user.
                usual = default_severity(key.rpartition(" ")[2])
                old, new = old or usual, new or usual
                if key.startswith("circuit") and None in (
                    self.old.rules.get(key), self.new.rules.get(key),
                ):  # fmt: skip
                    continue
            if old == new:
                continue
            what = "added" if old is None else "removed" if new is None else "changed"
            line = what if new in ("yes", "hidden") or old in ("yes", "hidden") else ""
            line = line or f"{old or 'none'}, now {new or 'none'}"
            self.add("rule", [what], key.replace("_", " "), before=old, after=new, lines=[line])


def _move_line(p: PinMove) -> str:
    where = " on the board" if p.on == "board" else ""
    return f"{p.ref}.{p.pin}: {p.before or 'no net'}, now {p.after or 'no net'}{where}"


def _rest(old: list, new: list, key) -> tuple[list, list]:
    """What is left on each side after equal items cancel out."""
    counts = Counter(map(key, new))
    gone = []
    for item in old:
        k = key(item)
        if counts[k]:
            counts[k] -= 1
        else:
            gone.append(item)
    come = []
    for item in new:
        k = key(item)
        if counts[k]:
            counts[k] -= 1
            come.append(item)
    return gone, come


def _discs(vias: Iterable[Via]) -> list[Marks]:
    found = [(v.x, v.y, v.size) for v in vias]
    return [Marks(discs=found[: shapes.MAX_MARKS])] if found else []


def _zone_settings(board: Board, known: Settings) -> list:
    same = len(known.zones) == len(board.zones)
    return known.zones if same else [None] * len(board.zones)


def _zone_name(z: Zone) -> str:
    return "Keep-out area" if z.keepout else z.net or "no net"


def _same_zone(x: tuple, y: tuple) -> float:
    (z, s), (w, t) = x, y
    same = (
        z.keepout == w.keepout
        and z.net == w.net
        and set(z.layers) == set(w.layers)
        and shapes.alike(z.polygon, w.polygon)
    )
    # Among zones that lie on each other, the one with the same settings is the twin.
    return (2 if s and t and s.values == t.values else 1) if same else 0


def _near_zone(x: tuple, y: tuple) -> float:
    (z, _), (w, _) = x, y
    if z.keepout != w.keepout:
        return 0
    a, b = (shapes.box_of([Marks(polygons=[p.polygon])]) for p in (z, w))
    wide, high = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if wide <= 0 or high <= 0:
        return 0
    both = wide * high
    areas = sum((c[2] - c[0]) * (c[3] - c[1]) for c in (a, b))
    likeness = both / (areas - both)
    agrees = (z.net == w.net) + bool(set(z.layers) & set(w.layers))
    return likeness * agrees if likeness > 0.2 and agrees else 0


def _size(loops: list) -> str:
    if not loops:
        return "no edge"
    xs = [p[0] for loop in loops for p in loop]
    ys = [p[1] for loop in loops for p in loop]
    return f"{round(max(xs) - min(xs), 2):g} × {round(max(ys) - min(ys), 2):g} mm"


def compare(
    a: Design, b: Design, old: Settings | None = None, new: Settings | None = None,
    names: tuple[str, str] = ("before", "after"), notes: Iterable[str] = (),
) -> tuple[Comparison, _Comparer]:  # fmt: skip
    """Everything that differs, and the comparer, whose `parts` and `nets` map old names to new."""
    comparer = _Comparer(a, b, old or Settings(), new or Settings())
    changes = comparer.run()
    found = Comparison(
        a=names[0], b=names[1], changes=changes, notes=list(notes), shift=comparer.shift
    )
    return found, comparer
