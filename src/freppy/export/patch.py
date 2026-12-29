from __future__ import annotations

import math
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path

from ..frep import Polygon
from ..ingest import load
from ..ingest.geometry import arc, polygons_within, segment_gap
from ..ingest.kicad_board import parse_board
from ..ingest.nets import unescape_net
from ..ingest.pad_shapes import drawn_copper, pad_loops, read_pad
from ..models import Design, Machine, Pad, Part, Track, Via, Zone
from .kicad import footprint_node, track_node, via_node, write_new
from .sexpr import ExportError, Raw, dump, n, node, nodes, parse, points_node
from .source import board_path, version
from .spans import Edits, Span, item_id, parse_spans

# KiCad 6 is the first with today's zone fills, 20261031 is KiCad 11.
OLDEST, NEWEST = 20211014, 20261031
_KICAD_8, _KICAD_9, _KICAD_10 = 20240108, 20241229, 20260206
_SHAPES = [
    f"{p}_{s}" for p in ("gr", "fp") for s in ("line", "arc", "rect", "circle", "poly", "curve")
]
# Copper this close to a changed item may shape a pour; no usual clearance is larger.
_REACH = 1.0
_STANDARD = {"Reference", "Value", "Footprint"}
_KINDS = {"attr", "smd", "through_hole"}
_POINT = re.compile(r"\(xy [^()]*\)")
_UNSEEN = "our own checks do not see"


def _r(value: float) -> float:
    return round(value, 6) + 0.0


def _track_key(t: Track) -> tuple:
    a, b = sorted([(_r(t.x1), _r(t.y1)), (_r(t.x2), _r(t.y2))])
    return t.layer, _r(t.width), a, b


def _via_key(v: Via) -> tuple:
    whole = "*.Cu" in v.layers or {"F.Cu", "B.Cu"} <= set(v.layers)
    span = ("*.Cu",) if whole else tuple(sorted(v.layers))
    return _r(v.x), _r(v.y), _r(v.size), _r(v.drill), span


def _bare(item):
    """An item without what an edit may change in place."""
    return item.model_copy(
        update={"net": None, **({"filled": {}} if isinstance(item, Zone) else {})}
    )


def _locked(item: list) -> bool:
    found = node(item, "locked")
    return found[1:2] != ["no"] if found else "locked" in item[1:]


def _is_teardrop(zone: list) -> bool:
    return node(node(zone, "attr") or [], "teardrop") is not None


def _pair(old: list, new: list, key: Callable) -> tuple[dict[int, str | None], list]:
    """Which old items stay, with their net now, and the new items that match none of them."""
    exact, loose = defaultdict(list), defaultdict(list)
    for i, item in enumerate(old):
        exact[key(item), item.net].append(i)
    left = []
    stays: dict[int, str | None] = {}
    for item in new:
        if same := exact[key(item), item.net]:
            stays[same.pop(0)] = item.net
        else:
            left.append(item)
    for i, item in enumerate(old):
        if i not in stays:
            loose[key(item)].append(i)
    added = []
    for item in left:
        if same := loose[key(item)]:
            stays[same.pop(0)] = item.net
        else:
            added.append(item)
    return stays, added


class _Patch:
    """One board file, the design read from it, and the design it should hold."""

    def __init__(self, text: str, old: Design, new: Design, name: str) -> None:
        self.old, self.new, self.name = old, new, name
        self.root = parse_spans(text)
        if self.root[0] != "kicad_pcb":
            raise ExportError(f"{name} is not a KiCad board")
        self.version = version(self.root)
        if self.version > NEWEST:
            raise ExportError(
                f"{name} was saved by a KiCad newer than 11 (format {self.version}), "
                "which is not supported yet"
            )
        if self.version < OLDEST:
            raise ExportError(
                f"{name} was saved by a KiCad older than 6 (format {self.version}); "
                "open and save it in a newer KiCad first"
            )
        self.edits = Edits(text)
        self.notes: list[str] = []
        self.raw, self.raw_parts, _ = parse_board(text)
        self._index()
        self._names()
        self.touched: list[Track | Via | Pad] = []
        self.written: set[str] = set()
        self.gone: dict[str, list[str]] = {}
        self.dropped: set[int] = set()
        self.ids = set(self._all_ids(self.root))
        self.members = {
            str(m) for g in nodes(self.root, "generated") for m in (node(g, "members") or [])[1:]
        }

    @staticmethod
    def _all_ids(tree: list) -> Iterable[str]:
        for item in tree:
            if isinstance(item, list) and item:
                if item[0] in ("uuid", "tstamp", "id") and len(item) > 1:
                    yield str(item[1])
                else:
                    yield from _Patch._all_ids(item)

    def _layers(self, item: list) -> list[str]:
        found: list[str] = []
        for name in [v for x in nodes(item, "layer", "layers") for v in x[1:]]:
            if name == "*.Cu":
                found += self.raw.layers
            elif name == "F&B.Cu":
                found += ["F.Cu", "B.Cu"]
            elif isinstance(name, str) and name.endswith(".Cu"):
                found.append(str(name))
        return list(dict.fromkeys(found))

    # Where the model's items stand in the file

    def _index(self) -> None:
        root, raw = self.root, self.raw
        self.footprints = list(nodes(root, "footprint", "module"))
        self.owner = {p.ref: f for p, f in zip(self.raw_parts, self.footprints, strict=True)}
        self.pads = [p for f in self.footprints for p in nodes(f, "pad") if read_pad(p)]
        self.tracks: list[tuple[Span, int]] = []
        for item in nodes(root, "segment", "arc"):
            count = 1
            if item[0] == "arc":
                ends = [tuple(map(float, node(item, k)[1:3])) for k in ("start", "mid", "end")]
                count = len(arc(*ends)) - 1
            self.tracks += [(item, count)] * count
        self.vias = list(nodes(root, "via"))
        self.zones = [
            z
            for f in (*self.footprints, root)
            for z in nodes(f, "zone")
            if self._layers(z) and self._modelled(z)
        ]
        self.copper: list[Span] = []
        for owner in (*self.footprints, root):
            for shape in nodes(owner, *_SHAPES):
                if layers := self._layers(shape):
                    self.copper += [shape] * (len(drawn_copper(shape)) * len(layers))
        self.inside = {id(s) for f in self.footprints for s in f if isinstance(s, Span)}
        found = [self.pads, self.tracks, self.vias, self.zones, self.copper]
        read = [raw.pads, raw.tracks, raw.vias, raw.zones, raw.copper]
        if [len(x) for x in found] != [len(x) for x in read]:
            raise ExportError(f"{self.name} has items that cannot be told apart")
        board = self.old.board
        given = [board.pads, board.tracks, board.vias, board.zones, board.copper]
        same = all(
            len(a) == len(b) and all(_bare(x) == _bare(y) for x, y in zip(a, b, strict=True))
            for a, b in zip(read, given, strict=True)
        )
        if not same or raw.outline != board.outline:
            raise ExportError(f"{self.name} has changed since the design was read from it")

    @staticmethod
    def _modelled(zone: list) -> bool:
        ring = node(node(zone, "polygon") or [], "pts")
        area = node(zone, "keepout")
        allowed = area is not None and (node(area, "tracks") or [""])[-1] != "not_allowed"
        return bool(ring and len(ring) > 1) and not allowed

    # Nets. The file may use other names than the design, which has those of the schematic.

    def _names(self) -> None:
        self.declared = {str(x[1]): str(x[2]) for x in nodes(self.root, "net") if len(x) > 2}
        self.by_name = not self.declared and self.version > _KICAD_9
        self.net_name: dict[str, str] = {}
        self.users: dict[str, set[str | None]] = defaultdict(set)
        clashes: dict[str, str] = {}
        old, raw = self.old.board, self.raw
        rows = [
            (self.pads, old.pads, raw.pads),
            ([t for t, _ in self.tracks], old.tracks, raw.tracks),
            (self.vias, old.vias, raw.vias),
            (self.zones, old.zones, raw.zones),
            (self.copper, old.copper, raw.copper),
        ]
        for items, ours, theirs in rows:
            for item, a, b in zip(items, ours, theirs, strict=True):
                if not b.net:
                    continue
                token = self._token(item)
                self.users[token].add(a.net)
                if a.net and self.net_name.setdefault(a.net, token) != token:
                    clashes[a.net] = token
        self.clashes = clashes

    def _token(self, item: list) -> str:
        """An item's net name as the file writes it."""
        label = node(item, "net_name") or node(item, "net")
        value = str(label[-1])
        return self.declared.get(value, value) if len(label) == 2 and label[0] == "net" else value

    def _file_net(self, name: str) -> str:
        self.written.add(name)
        if name in self.clashes:
            raise ExportError(f"the board has two nets that the schematic calls {name}")
        if name in self.net_name:
            return self.net_name[name]
        known = {*self.declared.values(), *self.users}
        token = next((t for t in sorted(known) if t and unescape_net(t) == name), None)
        if token and self.users.get(token):
            raise ExportError(f"the board uses the name {name} for another net of the schematic")
        if token is None:
            if unescape_net(name) != name:
                raise ExportError(f"the net name {name!r} cannot be written")
            token = name
            if not self.by_name:
                self._declare(name)
        self.net_name[name] = token
        return token

    def _declare(self, name: str) -> None:
        number = str(max((int(k) for k in self.declared if k.isdigit()), default=0) + 1)
        self.declared[number] = name
        rows = list(nodes(self.root, "net"))
        if not rows:
            raise ExportError(f"{self.name} has no net list")
        self.edits.add_after(rows[-1], n("net", Raw(number), name))

    def _net(self, name: str | None, pad: bool = False) -> list:
        """The net entry of a pad, or of a track or via."""
        if not name:
            return n("net", "") if self.by_name else n("net", Raw("0"))
        token = self._file_net(name)
        if self.by_name:
            return n("net", token)
        number = next(k for k, v in self.declared.items() if v == token)
        return n("net", Raw(number), *([token] if pad else []))

    def _set_net(self, item: Span, name: str | None, pad: bool = False) -> None:
        old = node(item, "net")
        if pad and not name:
            if old:
                self.edits.delete((old.start, old.end))
            return
        new = self._net(name, pad)
        if old:
            self.edits.replace((old.start, old.end), dump(new))
            return
        after = ("pinfunction", "pintype", "uuid", "tstamp")
        spots = [s for s, x in zip(item.spots, item, strict=True) if isinstance(x, list)]
        later = [s for s, x in zip(item.spots, item, strict=True)
                 if isinstance(x, list) and x[0] in after]  # fmt: skip
        start = later[0][0] if later else spots[-1][1]
        gap = self.edits.gap(start if later else spots[-1][0]) or " "
        self.edits.replace((start, start), dump(new) + gap if later else gap + dump(new))

    # What may not change, or not this way

    def _check_scope(self) -> None:
        old, new = self.old.board, self.new.board
        for what in ("outline", "layers", "thickness"):
            if getattr(old, what) != getattr(new, what):
                raise ExportError(f"a changed board {what} cannot be patched into {self.name}")
        parts = {p.ref: p for p in self.new.parts}
        if missing := [p.ref for p in self.old.parts if p.ref not in parts]:
            raise ExportError(f"removing {', '.join(missing[:10])} from the board is not supported")
        for part in self.old.parts:
            now = parts[part.ref]
            free = {"value", "footprint", "pins", "joined"}
            changed = [
                k
                for k in Part.model_fields
                if k not in free and getattr(part, k) != getattr(now, k)
            ]
            if changed:
                raise ExportError(f"{part.ref}: a changed {changed[0]} cannot be patched in")
            if part.footprint == now.footprint and [
                (p.number, p.name, p.etype) for p in part.pins
            ] != [(p.number, p.name, p.etype) for p in now.pins]:
                raise ExportError(f"{part.ref}: changed pins cannot be patched in")

    def _check_pins(self) -> None:
        """Every connection the edit made in the circuit must be on the pads too."""
        on = defaultdict(set)
        for pad in self.new.board.pads:
            on[pad.ref, pad.number].add(pad.net)
        before = {(p.ref, x.number): x.net for p in self.old.parts for x in p.pins}
        for part in self.new.parts:
            for pin in part.pins:
                key = (part.ref, pin.number)
                if key in before and before[key] == pin.net:
                    continue
                if key not in on:
                    raise ExportError(f"{part.ref} pin {pin.number} has no pad on the board")
                if on[key] != {pin.net}:
                    raise ExportError(
                        f"{part.ref} pin {pin.number} should be on {pin.net or 'no net'}, "
                        "but its pad is not"
                    )
        # A name can stand for one net in the schematic and for another on the board.
        placed = {(p.ref, p.number): p.net for p in self.old.board.pads}
        for net in self.old.nets:
            pins = [placed[x.ref, x.pin] for x in net.nodes if (x.ref, x.pin) in placed]
            if net.name in self.written and pins and net.name not in pins:
                raise ExportError(f"{net.name} is another net on the board than in the schematic")

    # The changes

    def run(self) -> str:
        self._check_scope()
        self._parts()
        self._pads()
        self._tracks()
        self._vias()
        self._copper()
        self._check_pins()
        self._zones()
        self._groups()
        if not self.edits:
            return self.edits.text
        text = self.edits.apply()
        self._prove(text)
        return text

    def _new_id(self) -> str:
        count = len(self.ids)
        while True:
            made = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.new.name}/patch/{count}"))
            if made not in self.ids:
                self.ids.add(made)
                return made
            count += 1

    def _id(self) -> list:
        return n("uuid" if self.version >= _KICAD_8 else "tstamp", self._new_id())

    def _remove(self, item: Span, what: str, instead: Iterable[str] = ()) -> None:
        if _locked(item):
            raise ExportError(f"{what} is locked; unlock it in KiCad to let the repair change it")
        own = item_id(item)
        if own in self.members:
            raise ExportError(f"{what} belongs to a length-tuning pattern")
        self.edits.delete((item.start, item.end))
        self.dropped.add(id(item))
        if own:
            self.gone[own] = list(instead)

    def _parts(self) -> None:
        old = {p.ref: p for p in self.old.parts}
        by_ref: dict[str, list[Pad]] = defaultdict(list)
        for pad in self.new.board.pads:
            by_ref[pad.ref].append(pad)
        self.redrawn: set[str] = set()
        for part in self.new.parts:
            before = old.get(part.ref)
            if before is None or before.footprint != part.footprint:
                self.redrawn.add(part.ref)
                self._draw(part, by_ref[part.ref], before)
            elif before.value != part.value:
                if part.ref not in self.owner:
                    raise ExportError(f"{part.ref} is not on the board")
                self._set_value(self.owner[part.ref], part)

    def _set_value(self, item: Span, part: Part) -> None:
        found = [p for p in nodes(item, "property") if p[1:2] == ["Value"] and len(p) > 2]
        found += [p for p in nodes(item, "fp_text") if p[1:2] == ["value"] and len(p) > 2]
        if not found:
            raise ExportError(f"{part.ref} has no value field on the board")
        for text in found:
            self.edits.replace(text.spots[2], dump([part.value])[1:-1])

    def _draw(self, part: Part, pads: list[Pad], before: Part | None) -> None:
        if not pads or part.placement is None:
            raise ExportError(f"{part.ref} needs a place and pads on the board")
        if self.version < _KICAD_8:
            raise ExportError(
                f"{part.ref}: a new footprint needs a board saved by KiCad 8 or newer"
            )
        made, notes = footprint_node(part, pads, self.old.board.layers, self.ids)
        if bad := [x for x in notes if _UNSEEN not in x]:
            raise ExportError(bad[0])
        self.notes += notes
        self.touched += pads
        for item in nodes(made, "pad"):
            if own := node(item, "net"):
                own[:] = self._net(own[-1], pad=True)
        if self.version < _KICAD_9:
            made[:] = [x for x in made if not (isinstance(x, list) and x[0] == "embedded_fonts")]
        if self.version > _KICAD_10:
            made[:] = [_as_transform(x) if x[:1] == ["at"] else x for x in made]
        if before is None:
            if not self.footprints:
                raise ExportError("a part cannot be added to a board without footprints")
            self.edits.add_after(self.footprints[-1], made)
            return
        item = self.owner.get(part.ref)
        if item is None:
            raise ExportError(f"{part.ref} is not on the board")
        if _locked(item) or next(nodes(item, "zone"), None):
            why = "is locked" if _locked(item) else "holds zones of its own"
            raise ExportError(f"{part.ref} {why}, so its footprint cannot be replaced")
        self._inherit(made, parse(self.edits.text[item.start : item.end]))
        self.edits.replace((item.start, item.end), self.edits.write(made, item))
        self.gone |= {i: [] for i in self._all_ids(item) if i != item_id(item)}
        self.touched += [p for p in self.old.board.pads if p.ref == part.ref]

    @staticmethod
    def _inherit(made: list, old: list) -> None:
        """Keep the link to the schematic, the fields and the flags of the replaced footprint."""
        if own := node(old, "uuid"):
            node(made, "uuid")[:] = own
        theirs = {p[1]: p for p in nodes(old, "property") if len(p) > 2}
        have = {p[1] for p in nodes(made, "property")}
        kept = [
            p for name, p in theirs.items() if name not in _STANDARD and (p[2] or name not in have)
        ]
        names = {p[1] for p in kept}
        made[:] = [
            x for x in made
            if not (isinstance(x, list) and (x[0] in ("path", "sheetname", "sheetfile")
                                             or (x[0] == "property" and x[1] in names)))
        ]  # fmt: skip
        spot = max(i for i, x in enumerate(made) if isinstance(x, list) and x[0] == "property") + 1
        made[spot:spot] = [*kept, *nodes(old, "path", "sheetname", "sheetfile")]
        flags = [x for x in (node(old, "attr") or []) if x not in _KINDS]
        if flags:
            attr = node(made, "attr")
            if attr is None:
                attr = n("attr")
                made.append(attr)
            attr += [x for x in flags if x not in attr]

    def _pads(self) -> None:
        now = defaultdict(list)
        for pad in self.new.board.pads:
            now[pad.ref].append(pad)
        seen: Counter[str] = Counter()
        kept = Counter(p.ref for p in self.old.board.pads)
        known = {p.ref for p in self.old.parts} | set(self.owner) | self.redrawn
        if extra := sorted(r for r in now if r not in known):
            raise ExportError(f"pads of unknown parts: {', '.join(extra[:10])}")
        for ref, pads in now.items():
            if ref not in self.redrawn and len(pads) != kept[ref]:
                raise ExportError(f"{ref} has other pads than in {self.name}")
        parts = {p.ref: p for p in self.new.parts}
        waiting = []
        for item, old, raw in zip(self.pads, self.old.board.pads, self.raw.pads, strict=True):
            if old.ref in self.redrawn:
                continue
            place = seen[old.ref]
            seen[old.ref] += 1
            new = now[old.ref][place] if place < len(now[old.ref]) else None
            if new is None or _bare(new) != _bare(old):
                raise ExportError(f"{old.ref} has moved or changed pads")
            if new.net == old.net:
                if old.net and not raw.net:
                    waiting.append((item, old.net))
                continue
            self._set_net(item, new.net, pad=True)
            self.touched.append(new)
            pin = parts[old.ref].pin(old.number) if old.ref in parts else None
            kind = node(item, "pintype")
            if new.net and pin and not pin.no_connect and kind:
                base, plus, _ = str(kind[1]).partition("+")
                if plus:
                    self.edits.replace(kind.spots[1], dump([base])[1:-1])
        self.waiting = waiting

    def _tracks(self) -> None:
        old = self.old.board.tracks
        stays, added = _pair(old, self.new.board.tracks, _track_key)
        self.lost: list[Track | Via] = []
        at = 0
        like = None
        while at < len(old):
            item, count = self.tracks[at]
            pieces = range(at, at + count)
            at += count
            left = [i for i in pieces if i in stays]
            nets = {stays[i] for i in left}
            if len(left) == count and len(nets) == 1:
                like = item
                if stays[left[0]] != old[left[0]].net:
                    self._set_net(item, stays[left[0]])
                    self.touched += [old[i] for i in pieces]
                continue
            rest = [old[i].model_copy(update={"net": stays[i]}) for i in left]
            t = old[pieces[0]]
            made = [track_node(p, self._net(p.net), self._id()) for p in rest]
            self._remove(
                item, f"a track of {t.net or 'no net'} at {t.x1:g}, {t.y1:g}",
                [item_id(x) for x in made],
            )  # fmt: skip
            for x in made:
                self.edits.add_after(item, x)
            self.lost += [old[i] for i in pieces if i not in stays]
        tracks = [t for t, _ in self.tracks]
        like = like or next(iter(tracks or self.vias or reversed(self.footprints)), None)
        for t in added:
            if t.width <= 0 or t.layer not in self.raw.layers:
                raise ExportError(f"a new track on {t.layer} is not usable")
            self._add(like, track_node(t, self._net(t.net), self._id()))
        self.touched += [*self.lost, *added]

    def _add(self, like: Span | None, item: list) -> None:
        if like is None:
            raise ExportError(f"{self.name} has nothing to route")
        self.edits.add_after(like, item)

    def _vias(self) -> None:
        old = self.old.board.vias
        stays, added = _pair(old, self.new.board.vias, _via_key)
        for i, item in enumerate(self.vias):
            if i not in stays:
                self._remove(
                    item, f"a via of {old[i].net or 'no net'} at {old[i].x:g}, {old[i].y:g}"
                )
                self.lost.append(old[i])
                self.touched.append(old[i])
            elif stays[i] != old[i].net:
                self._set_net(item, stays[i])
                self.touched.append(old[i])
        tracks = [t for t, _ in self.tracks]
        like = next(
            iter([*reversed(self.vias), *reversed(tracks), *reversed(self.footprints)]), None
        )
        for v in added:
            self._add(like, via_node(v, self.raw.layers, self._net(v.net), self._id()))
        self.touched += added

    def _copper(self) -> None:
        left = iter(self.new.board.copper)
        ahead = next(left, None)
        gone: Counter[int] = Counter()
        for item, old in zip(self.copper, self.old.board.copper, strict=True):
            if ahead is not None and ahead == old:
                ahead = next(left, None)
            elif old.ref not in self.redrawn:
                gone[id(item)] += 1
        if ahead is not None:
            raise ExportError("new copper drawings cannot be patched in")
        whole = Counter(id(x) for x in self.copper)
        for item in {id(x): x for x in self.copper}.values():
            if not gone[id(item)]:
                continue
            where = "a drawing on copper"
            if id(item) in self.inside:
                raise ExportError(f"{where} belongs to a footprint and cannot be removed")
            if gone[id(item)] != whole[id(item)]:
                raise ExportError(f"{where} would have to go in part")
            self._remove(item, where)

    # Zones

    def _owner(self, polygon: list, layer: set[str], net: str | None) -> Track | None:
        """The track a teardrop was drawn for: the one that runs furthest inside it."""
        shape, best, most = Polygon((tuple(polygon),)), None, 0.0
        xs, ys = zip(*polygon, strict=True)
        for t in self.old.board.tracks:
            if t.net != net or t.layer not in layer:
                continue
            if max(t.x1, t.x2) < min(xs) or min(t.x1, t.x2) > max(xs):
                continue
            if max(t.y1, t.y2) < min(ys) or min(t.y1, t.y2) > max(ys):
                continue
            steps = [i / 40 for i in range(41)]
            line = (
                [t.x1 + (t.x2 - t.x1) * s for s in steps],
                [t.y1 + (t.y2 - t.y1) * s for s in steps],
            )
            inside = float((shape.distance(*line) <= 0).mean()) * math.dist(
                (t.x1, t.y1), (t.x2, t.y2)
            )
            if inside > most:
                best, most = t, inside
        return best

    def _spent(self, item: Span, zone: Zone) -> bool:
        """Whether a teardrop has lost its track, via or pad."""
        if not _is_teardrop(item):
            return False
        lost = [x for x in self.lost if x.net == zone.net]
        for x in lost:
            if isinstance(x, Via):
                spot = (x.x, x.y)
                if segment_gap(spot, spot, zone.polygon) < x.size / 2:
                    return True
        if not any(isinstance(x, Track) for x in lost):
            return False
        owner = self._owner(zone.polygon, set(zone.layers), zone.net)
        return any(x is owner for x in lost)

    def _zones(self) -> None:
        old, now = self.old.board.zones, iter(self.new.board.zones)
        ahead = next(now, None)
        self.kept: list[Zone] = []
        fills: list[tuple[Span, Zone, Zone, Zone]] = []
        spent = 0
        for item, zone, raw in zip(self.zones, old, self.raw.zones, strict=True):
            same = ahead is not None and _bare(ahead) == _bare(zone) and ahead.net == zone.net
            if not same and not _is_teardrop(item):
                raise ExportError(
                    f"a changed zone on {zone.net or 'no net'} cannot be patched into {self.name}"
                )
            new = ahead if same else None
            if same:
                ahead = next(now, None)
            if new is None or self._spent(item, zone):
                self._remove(item, f"a teardrop of {zone.net}")
                spent += 1
                continue
            self.kept.append(new)
            fills.append((item, zone, new, raw))
        if ahead is not None:
            raise ExportError(f"a new zone on {ahead.net or 'no net'} cannot be patched in")
        if spent:
            self.notes.append(
                f"{spent} teardrop(s) went with the copper they belong to; KiCad draws new ones"
            )
        stale = self._stale(fills)
        for i, (item, zone, new, raw) in enumerate(fills):
            if new.keepout:
                continue
            if new.filled and new.filled not in (raw.filled, zone.filled):
                self._fill(item, new)
            elif i in stale or (zone.filled and not new.filled):
                for old_fill in nodes(item, "filled_polygon", "fill_segments", "filled_segments"):
                    self.edits.delete((old_fill.start, old_fill.end))

    def _stale(self, fills: list) -> set[int]:
        """Zones whose saved copper the changes may reshape, directly or through another zone."""
        pours = {i: f[2] for i, f in enumerate(fills) if not f[2].keepout}
        stale = {i for i, z in pours.items() if any(self._near(x, z) for x in self.touched)}
        fresh = list(stale)
        while fresh:
            one = pours[fresh.pop()]
            for i, z in pours.items():
                if i in stale or not set(z.layers) & set(one.layers):
                    continue
                if polygons_within(one.polygon, z.polygon, _REACH):
                    stale.add(i)
                    fresh.append(i)
        return stale

    @staticmethod
    def _near(item: Track | Via | Pad, zone: Zone) -> bool:
        on = {item.layer} if isinstance(item, Track) else set(item.layers)
        if on and not on & set(zone.layers):
            return False
        if isinstance(item, Pad):
            return any(polygons_within(loop, zone.polygon, _REACH) for loop in pad_loops(item))
        if isinstance(item, Track):
            a, b, half = (item.x1, item.y1), (item.x2, item.y2), item.width / 2
        else:
            a = b = (item.x, item.y)
            half = item.size / 2
        return segment_gap(a, b, zone.polygon) <= half + _REACH

    def _fill(self, item: Span, zone: Zone) -> None:
        for old in nodes(item, "filled_polygon", "fill_segments", "filled_segments"):
            self.edits.delete((old.start, old.end))
        rows = [
            n("filled_polygon", n("layer", layer), points_node(loop))
            for layer in zone.layers
            for loop in zone.filled.get(layer, [])
        ]
        put_fill(self.edits, item, self.version, [dump(r) for r in rows])

    def _groups(self) -> None:
        for item, net in self.waiting:
            if net in self.written:
                self._set_net(item, net, pad=True)
        groups = list(nodes(self.root, "group"))
        while True:
            emptied = [
                g for g in groups
                if id(g) not in self.dropped
                and (m := [str(x) for x in (node(g, "members") or [])[1:]])
                and all(self.gone.get(x) == [] for x in m)
            ]  # fmt: skip
            if not emptied:
                break
            for group in emptied:
                self.edits.delete((group.start, group.end))
                self.dropped.add(id(group))
                self.gone[item_id(group) or ""] = []
        for group in groups:
            row = node(group, "members")
            if id(group) in self.dropped or not row:
                continue
            for spot, name in zip(row.spots[1:], row[1:], strict=True):
                if (instead := self.gone.get(str(name))) is None:
                    continue
                if instead:
                    self.edits.replace(spot, " ".join(dump([x])[1:-1] for x in instead))
                else:
                    self.edits.delete(spot)

    # Proof

    def _prove(self, text: str) -> None:
        """Read the result as any loader would and compare it with the design."""
        board, parts, _ = parse_board(text)
        names = {unescape_net(token): name for name, token in self.net_name.items()}

        def net(item) -> str | None:
            return names.get(item.net, item.net) or None

        def fail(what: str) -> None:
            raise ExportError(f"the patched board would not match the design: {what}")

        wanted, got = defaultdict(list), defaultdict(list)
        for pad in self.new.board.pads:
            wanted[pad.ref].append(pad)
        for pad in board.pads:
            got[pad.ref].append(pad)
        open_ = {id(i) for i, _ in self.waiting}
        excused = {
            (p.ref, p.number)
            for i, p in zip(self.pads, self.old.board.pads, strict=True)
            if id(i) in open_
        }
        if set(wanted) != set(got):
            fail("its parts")
        for ref, pads in wanted.items():
            theirs = got[ref]
            if ref in self.redrawn:
                key = lambda p: (p.number, round(p.x, 3), round(p.y, 3))
                pads, theirs = sorted(pads, key=key), sorted(theirs, key=key)
            if len(pads) != len(theirs):
                fail(f"the pads of {ref}")
            for a, b in zip(pads, theirs, strict=True):
                near = math.dist((a.x, a.y), (b.x, b.y)) < 0.002 and a.number == b.number
                loose = not a.net or (not b.net and (ref, a.number) in excused)
                if not near or (a.net != net(b) and not (loose and not b.net)):
                    fail(f"pad {ref}.{a.number}")
        for what, key in (("tracks", _track_key), ("vias", _via_key)):
            a = Counter((key(x), x.net or None) for x in getattr(self.new.board, what))
            b = Counter((key(x), net(x)) for x in getattr(board, what))
            if a != b:
                fail(what)
        zones = board.zones
        if self.redrawn:
            zones = [z for z in zones if any(_bare(z) == _bare(k) for k in self.kept)]
        if [(_bare(z), z.net or None) for z in self.kept] != [(_bare(z), net(z)) for z in zones]:
            fail("zones")
        values = {p.ref: p.value for p in parts}
        before = {p.ref: p.value for p in self.old.parts}
        for part in self.new.parts:
            if part.value != before.get(part.ref) and values.get(part.ref) != part.value:
                fail(f"the value of {part.ref}")


def _as_transform(at: list) -> list:
    """The place of a part as KiCad 11 saves it."""
    x, y, turn = (*at[1:4], Raw("0"))[:3]
    return n("transform", n("translate", x, y), n("rotate", turn), n("scale", Raw("1"), Raw("1")))


def _laid_out(polygon: str, step: str, line: str) -> str:
    """A filled polygon in the layout KiCad saves, so that equal copper gives equal lines."""
    head, _, body = polygon.partition("(pts")
    if "(arc" in body:
        return "".join(line + step * 2 + x for x in dump(parse(polygon), 2).split("\n\t\t"))
    layer = " ".join(head.removeprefix("(filled_polygon").split()).replace(") (", ")\n(")
    rows = [""]
    for point in _POINT.findall(body):
        # KiCad 8 and later fill a line until it has passed this column.
        if rows[-1] and (step != "\t" or len(rows[-1]) + 4 >= 99):
            rows.append("")
        rows[-1] += f" {point}" if rows[-1] else point
    lines = [(2, "(filled_polygon"), *((3, x) for x in layer.split("\n")), (3, "(pts")]
    lines += [*((4, r) for r in rows), (3, ")"), (2, ")")]
    return "".join(line + step * depth + text for depth, text in lines)


def put_fill(edits: Edits, zone: Span, saved_as: int, polygons: list[str]) -> None:
    """Add filled areas, given as text, at the end of a zone."""
    if not polygons:
        return
    last = next(x for x in reversed(zone) if isinstance(x, Span) and x[0] != "filled_polygon")
    step = "\t" if "\t" in edits.gap(last.start) else "  "
    text = "".join(_laid_out(p, step, edits.line) for p in polygons)
    edits.replace((last.end, last.end), text)
    if (fill := node(zone, "fill")) and "yes" not in fill[1:]:
        edits.replace((fill.spots[0][1],) * 2, " yes")
    if saved_as <= _KICAD_9:
        # Without this flag KiCad 9 and older widen each area by half the minimum thickness.
        flag = node(zone, "filled_areas_thickness")
        if flag is None:
            spot = node(zone, "polygon").start
            edits.replace((spot, spot), "(filled_areas_thickness no)" + edits.gap(spot))
        elif flag[1:] != ["no"]:
            edits.replace((flag.start, flag.end), "(filled_areas_thickness no)")


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="surrogateescape")


def write_text(path: Path, text: str) -> None:
    with path.open("xb") as f:
        f.write(text.encode("utf-8", errors="surrogateescape"))


def patch_text(
    text: str, original: Design, design: Design, name: str = "the board"
) -> tuple[str, list[str]]:
    """The board file `text` with only the changes from `original` to `design`, and notes."""
    if original.board is None or design.board is None:
        raise ExportError(f"{design.name} has no board")
    patch = _Patch(text, original, design, name)
    return patch.run(), patch.notes


def patch_kicad_pcb(
    design: Design, path: Path, original: Design | None = None, machine: Machine | None = None
) -> list[str]:
    """Write the board `design` came from with only its edits patched in, as the new file `path`.

    `original` is the design as it was loaded; without it the source is loaded again. Everything
    else in the file keeps its exact text. Zones that the edits touch lose their saved fill, so
    run `refill_zones` next. Raises ExportError, and writes nothing, when an edit cannot be
    patched in without losing something. `machine` works as in `write_kicad_pcb`.
    """
    source = board_path(design)
    if source is None or not source.is_file():
        raise ExportError(f"{design.name} has no KiCad board file to patch")
    old = original or load(design.source)
    text, notes = patch_text(read_text(source), old, design, source.name)
    write_new(Path(path), machine, lambda target: write_text(target, text))
    return notes
