from __future__ import annotations

import copy
import math
import re
import uuid
from dataclasses import dataclass, field

from ...export.sexpr import Raw, dump, n
from ...models import Design, Part
from .circuit import Block, Circuit, blocks_of, natural
from .library import GRID, OWN, Drawing
from .place import NoRoom, Picture, paint
from .shapes import Label, Placed, turn

VERSION = 20250114
# Width and height in mm. The larger ones are for a chip that fills a page alone.
PAPERS = {
    "A5": (210, 148),
    "A4": (297, 210),
    "A3": (420, 297),
    "A2": (594, 420),
    "A1": (841, 594),
    "A0": (1189, 841),
}
MARGIN = 14
TITLE_BLOCK = 34
GAP = 3
FRAME = 2
HEAD = 3


@dataclass(eq=False)
class Spread:
    """Where a block stands on its page, in grid steps."""

    picture: Picture
    block: Block
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0


@dataclass
class Page:
    name: str
    paper: str
    spreads: list[Spread]


@dataclass
class Schematic:
    """`files` holds the root sheet first. `names` maps each net to what KiCad will call it."""

    name: str
    files: dict[str, str]
    names: dict[str, str]
    pages: list[Page]
    circuit: Circuit
    library: str | None = None
    # Sheet path and symbol id of each part, as a board links to them.
    links: dict[str, tuple[str, str, str]] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return next(iter(self.files.values()))

    @property
    def own_symbols(self) -> list[str]:
        return [r for r, d in self.circuit.drawings.items() if d.own]


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:50] or "board"


def escape(net: str) -> str:
    return net.replace("/", "{slash}")


def draw(
    design: Design, *, name: str | None = None, titles: dict[str, str] | None = None
) -> Schematic:
    """A KiCad schematic of the design's netlist. The same design gives the same files."""
    name = safe_name(name or design.name)
    circuit = Circuit(design, titles)
    apart: frozenset[str] = frozenset()
    while True:
        blocks = blocks_of(circuit, apart)
        wide = _shared(circuit, blocks)
        try:
            spreads = _painted(circuit, blocks, wide)
            break
        except _Crowded as crowded:
            apart |= crowded.refs
    return _Writer(name, design, circuit, _pages(circuit, spreads), wide).run()


class _Crowded(Exception):
    def __init__(self, refs: set[str]) -> None:
        super().__init__(", ".join(sorted(refs)))
        self.refs = refs


def _painted(circuit: Circuit, blocks: list[Block], wide: set[str]) -> list[Spread]:
    ranks = _ranks(circuit, blocks)
    spreads = []
    for i in sorted(range(len(blocks)), key=lambda i: (ranks[i][0], i)):
        block, right = blocks[i], ranks[i][1]
        try:
            picture = paint(circuit, block, wide, right)
        except NoRoom:
            if len(block.anchors) > 1:
                raise _Crowded({a.ref for a in block.anchors[1:]}) from None
            picture = paint(circuit, block, wide, right, plain=True)
        spreads.append(_framed(picture, block))
    return spreads


def _shared(circuit: Circuit, blocks: list[Block]) -> set[str]:
    """Signals that more than one block uses."""
    found = {}
    for i, block in enumerate(blocks):
        for ref in block.refs():
            for net in circuit.nets_of(circuit.parts[ref]):
                found.setdefault(net, set()).add(i)
    return {net for net, where in found.items() if len(where) > 1 and not circuit.is_rail(net)}


def _ranks(circuit: Circuit, blocks: list[Block]) -> list[tuple[int, bool]]:
    """Column from left to right for each block, and whether its plug points into the page."""
    home = {ref: i for i, b in enumerate(blocks) for ref in b.refs()}
    gives, takes = {"output", "power_out"}, {"input"}
    plug = [bool(b.anchors) and circuit.is_connector(b.anchors[0]) for b in blocks]
    score = [0] * len(blocks)
    feeds = [False] * len(blocks)
    arrows: set[tuple[int, int]] = set()
    for net, users in circuit.users.items():
        kinds = [(home[r], circuit.pin_type(r, p)) for r, p in users if r in home]
        out = {i for i, k in kinds if k in gives and not plug[i]}
        into = {i for i, k in kinds if k in takes and not plug[i]}
        if circuit.is_rail(net):
            if circuit.level[net] != 0 and not out:
                for i, b in enumerate(blocks):
                    feeds[i] |= plug[i] and net in b.flags
            continue
        arrows |= {(a, b) for a in out for b in into if a != b}
        for i in {i for i, _ in kinds if plug[i]}:
            score[i] += bool(into) - bool(out)
    rank = [1] * len(blocks)
    for _ in range(3):
        for a, b in sorted(arrows):
            if (b, a) not in arrows and rank[b] <= rank[a] < 4:
                rank[b] = rank[a] + 1
    last = max(rank, default=1)
    made = []
    for i, block in enumerate(blocks):
        if block.loose:
            made.append((last + 2, True))
        elif plug[i]:
            first = feeds[i] or score[i] > 0
            made.append((0 if first else last + 1, first))
        else:
            made.append((rank[i], True))
    return made


def _framed(picture: Picture, block: Block) -> Spread:
    x0, y0, x1, y1 = picture.extent()
    left, top = math.floor(x0) - FRAME, math.floor(y0) - FRAME - HEAD
    width = max(math.ceil(x1) + FRAME - left, math.ceil(len(picture.title) * 1.35) + 3)
    height = math.ceil(y1) + FRAME - top
    # An even size keeps every block on the 2.54 mm grid of its neighbours.
    spread = Spread(picture, block, width=width + width % 2, height=height + height % 2)
    spread.x, spread.y = -left, -top
    return spread


def _columns(spreads: list[Spread], high: float) -> list[list[Spread]]:
    columns: list[list[Spread]] = []
    used = 0.0
    for s in spreads:
        if columns and used + GAP + s.height <= high:
            columns[-1].append(s)
            used += GAP + s.height
        else:
            columns.append([s])
            used = s.height
    return columns


def _size(columns: list[list[Spread]]) -> tuple[int, int]:
    wide = sum(max(s.width for s in c) for c in columns) + GAP * (len(columns) - 1)
    return wide, max(sum(s.height for s in c) + GAP * (len(c) - 1) for c in columns)


def _room(paper: str) -> tuple[float, float]:
    w, h = PAPERS[paper]
    return (w - 2 * MARGIN) / GRID, (h - 2 * MARGIN - TITLE_BLOCK) / GRID


def _fit(spreads: list[Spread], paper: str) -> list[list[Spread]] | None:
    """Columns from left to right, as low as they can be on this paper."""
    wide, high = _room(paper)
    if max(s.height for s in spreads) > high:
        return None
    for h in range(max(s.height for s in spreads), int(high) + 1):
        columns = _columns(spreads, h)
        if _size(columns)[0] <= wide:
            return columns
    return None


def _set_out(columns: list[list[Spread]], paper: str) -> list[Spread]:
    wide, high = _size(columns)
    room = _room(paper)
    start = MARGIN / GRID
    x = int(start + max(0, (room[0] - wide) / 2)) // 2 * 2
    top = int(start + max(0, (room[1] - high) / 3)) // 2 * 2
    placed = []
    for column in columns:
        broad = max(s.width for s in column)
        y = top
        for s in column:
            s.x, s.y, s.width = s.x + x, s.y + y, broad
            placed.append(s)
            y += s.height + GAP + GAP % 2
        x += broad + GAP + GAP % 2
    return placed


def _by_team(circuit: Circuit, spreads: list[Spread]) -> list[list[Spread]]:
    """Each chip with the blocks that share most signals with it."""

    def signals(s: Spread) -> set[str]:
        nets = {n for r in s.block.refs() for n in circuit.nets_of(circuit.parts[r])}
        return {n for n in nets if not circuit.is_rail(n)}

    reach = [signals(s) for s in spreads]
    chips = [
        i for i, s in enumerate(spreads)
        if s.block.anchors and not circuit.is_connector(s.block.anchors[0])
    ] or [0]  # fmt: skip
    teams = {i: [i] for i in chips}
    for i in range(len(spreads)):
        if i not in teams:
            best = max(chips, key=lambda c: (len(reach[i] & reach[c]), -c))
            teams[best].append(i)
    return [[spreads[i] for i in sorted(team)] for team in teams.values()]


def _pages(circuit: Circuit, spreads: list[Spread]) -> list[Page]:
    if not spreads:
        return [Page("", "A4", [])]
    for paper in ("A5", "A4", "A3"):
        if columns := _fit(spreads, paper):
            return [Page("", paper, _set_out(columns, paper))]
    pages = []
    group: list[Spread] = []

    def close() -> None:
        paper = next((p for p in PAPERS if _fit(group, p)), "A0")
        group.sort(key=spreads.index)
        columns = _fit(group, paper) or [[s] for s in group]
        first = next((s.block for s in group if s.block.anchors), group[0].block)
        name = first.anchors[0].ref + " " + first.anchors[0].value if first.anchors else first.title
        pages.append(Page(name[:40], paper, _set_out(columns, paper)))

    for team in _by_team(circuit, spreads):
        if group and not _fit(sorted([*group, *team], key=spreads.index), "A3"):
            close()
            group = []
        for s in team:
            if group and not _fit([*group, s], "A3"):
                close()
                group = []
            group.append(s)
    close()
    seen: dict[str, int] = {}
    for page in pages:
        page.name = re.sub(r"[/\\:*?\"<>|{}]+", "_", page.name).strip() or "Sheet"
        seen[page.name] = seen.get(page.name, 0) + 1
        if seen[page.name] > 1:
            page.name += f" {seen[page.name]}"
    return pages


def _font(size: float = GRID, *more: list) -> list:
    return n("effects", n("font", n("size", size, size), *more))


def _hidden() -> list:
    return n("effects", n("font", n("size", GRID, GRID)), n("hide", Raw("yes")))


class _Writer:
    def __init__(
        self, name: str, design: Design, circuit: Circuit, pages: list[Page], wide: set[str]
    ) -> None:
        self.name = name
        self.design = design
        self.circuit = circuit
        self.pages = pages
        self.wide = wide
        self.root = self._uuid("root")
        self.names: dict[str, str] = {}
        self.links: dict[str, tuple[str, str, str]] = {}
        self.power_count = 0

    def _uuid(self, *what: object) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(["freppy", self.name, *map(str, what)])))

    def _id(self, *what: object) -> list:
        return n("uuid", self._uuid(*what))

    def run(self) -> Schematic:
        single = len(self.pages) == 1
        files = {}
        root = f"{self.name}.kicad_sch"
        if single:
            files[root] = self._sheet(self.pages[0], f"/{self.root}", self.root, "/", 0)
        else:
            files[root] = ""
            sheets = []
            for i, page in enumerate(self.pages, 1):
                own = self._uuid("sheet", i)
                file = f"{self.name}-{i}.kicad_sch"
                sheets.append(self._sheet_symbol(page, i, own, file))
                files[file] = self._sheet(
                    page, f"/{self.root}/{own}", self._uuid("file", i), f"/{page.name}/", i
                )
            files[root] = self._document(self.root, "A4", [], [*sheets, *self._index()], pages=True)
        names = {
            old: self.names[new] for old, new in self.circuit.shown.items() if new in self.names
        }
        drawn = Schematic(self.name, files, names, self.pages, self.circuit, links=self.links)
        drawn.library = self._library()
        return drawn

    def _library(self) -> str | None:
        own = [d for d in self.circuit.drawings.values() if d.own]
        if not own:
            return None
        trees = [d.tree for d in sorted(own, key=lambda d: d.lib_id)]
        return dump(n("kicad_symbol_lib", n("version", Raw("20241209")), n("generator", "freppy"),
                      n("generator_version", "9.0"), *trees)) + "\n"  # fmt: skip

    def _document(
        self, own: str, paper: str, symbols: list[list], body: list[list], pages: bool = False
    ) -> str:
        tree = n(
            "kicad_sch", n("version", Raw(str(VERSION))), n("generator", "freppy"),
            n("generator_version", "9.0"), n("uuid", own), n("paper", paper),
            n("title_block", n("title", self.design.name[:80])),
            n("lib_symbols", *symbols), *body,
        )  # fmt: skip
        if own == self.root:
            tree.append(n("sheet_instances", n("path", "/", n("page", "1"))))
        tree.append(n("embedded_fonts", Raw("no")))
        return dump(tree) + "\n"

    def _index(self) -> list[list]:
        return [
            n("text", "Each box is a sheet of this drawing.", n("exclude_from_sim", Raw("no")),
              n("at", 25.4, 25.4, 0),
              n("effects", n("font", n("size", 2, 2)), n("justify", Raw("left"))),
              self._id("index"))
        ]  # fmt: skip

    def _sheet_symbol(self, page: Page, i: int, own: str, file: str) -> list:
        column, line = (i - 1) % 3, (i - 1) // 3
        x, y = 25.4 + column * 83.82, 38.1 + line * 38.1
        left = Raw("left")
        return n(
            "sheet", n("at", x, y), n("size", 76.2, 25.4), n("exclude_from_sim", Raw("no")),
            n("in_bom", Raw("yes")), n("on_board", Raw("yes")), n("dnp", Raw("no")),
            n("stroke", n("width", 0.1524), n("type", Raw("solid"))),
            n("fill", n("color", 0, 0, 0, 0)), n("uuid", own),
            n("property", "Sheetname", page.name, n("at", x, y - 0.7, 0),
              n("effects", n("font", n("size", GRID, GRID)), n("justify", left, Raw("bottom")))),
            n("property", "Sheetfile", file, n("at", x, y + 26, 0),
              n("effects", n("font", n("size", GRID, GRID)), n("justify", left, Raw("top")))),
            n("instances", n("project", self.name,
                             n("path", f"/{self.root}", n("page", str(i + 1))))),
        )  # fmt: skip

    # One page

    def _sheet(self, page: Page, path: str, own: str, prefix: str, index: int) -> str:
        used: dict[str, Drawing] = {}
        body: list[list] = []
        for k, spread in enumerate(page.spreads):
            body += self._frame(spread, page, index, k)
            here = f"{index}.{k}"
            for p, (point, _) in enumerate(spread.picture.dots):
                x, y = self._at(spread, *point)
                body.append(n("junction", n("at", x, y), n("diameter", 0),
                              n("color", 0, 0, 0, 0), self._id("dot", here, p)))  # fmt: skip
            for p, point in enumerate(spread.picture.open_pins):
                body.append(
                    n("no_connect", n("at", *self._at(spread, *point)), self._id("open", here, p))
                )
            for p, w in enumerate(spread.picture.wires):
                points = n("pts", n("xy", *self._at(spread, w.x1, w.y1)),
                           n("xy", *self._at(spread, w.x2, w.y2)))  # fmt: skip
                body.append(n("wire", points, n("stroke", n("width", 0), n("type", Raw("default"))),
                              self._id("wire", here, p)))  # fmt: skip
            for p, label in enumerate(spread.picture.labels):
                body.append(self._label(spread, label, prefix, self._id("label", here, p)))
            for p, symbol in enumerate(spread.picture.symbols):
                used[symbol.drawing.lib_id] = symbol.drawing
                body.append(self._symbol(spread, symbol, path, prefix, f"{here}.{p}"))
        symbols = []
        for lib_id in sorted(used):
            tree = copy.copy(used[lib_id].tree)
            tree[1] = lib_id
            symbols.append(tree)
        order = [
            "rectangle",
            "text",
            "junction",
            "no_connect",
            "wire",
            "label",
            "global_label",
            "symbol",
        ]
        body.sort(key=lambda item: order.index(item[0]))
        return self._document(own, page.paper, symbols, body)

    @staticmethod
    def _at(spread: Spread, x: float, y: float) -> tuple[float, float]:
        return round((x + spread.x) * GRID, 4), round((y + spread.y) * GRID, 4)

    def _frame(self, spread: Spread, page: Page, index: int, k: int) -> list[list]:
        x0, y0, _, _ = spread.picture.extent()
        left, top = math.floor(x0) - FRAME, math.floor(y0) - FRAME - HEAD
        a = self._at(spread, left, top)
        b = self._at(spread, left + spread.width, top + spread.height)
        return [
            n("rectangle", n("start", *a), n("end", *b),
              n("stroke", n("width", 0), n("type", Raw("dash"))), n("fill", n("type", Raw("none"))),
              self._id("frame", index, k)),
            n("text", spread.picture.title or "Parts", n("exclude_from_sim", Raw("no")),
              n("at", a[0] + 1.27, a[1] + 2.2, 0),
              n("effects", n("font", n("size", 1.6, 1.6), n("bold", Raw("yes"))),
                n("justify", Raw("left"))),
              self._id("title", index, k)),
        ]  # fmt: skip

    def _label(self, spread: Spread, label: Label, prefix: str, own: list) -> list:
        x, y = self._at(spread, label.x, label.y)
        angle = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}[label.side]
        side = Raw("left" if angle in (0, 90) else "right")
        if label.wide:
            self.names[label.net] = escape(label.net)
            return n(
                "global_label", escape(label.net), n("shape", Raw(label.shape)), n("at", x, y, angle),
                n("effects", n("font", n("size", GRID, GRID)), n("justify", side)), own,
                n("property", "Intersheetrefs", "${INTERSHEET_REFS}", n("at", x, y, 0), _hidden()),
            )  # fmt: skip
        self.names.setdefault(label.net, prefix + escape(label.net))
        return n("label", escape(label.net), n("at", x, y, angle),
                 n("effects", n("font", n("size", GRID, GRID)), n("justify", side, Raw("bottom"))),
                 own)  # fmt: skip

    def _symbol(self, spread: Spread, s: Placed, path: str, prefix: str, where: str) -> list:
        x, y = self._at(spread, s.x, s.y)
        part = s.part
        if part is None:
            self.power_count += 1
            flag = s.drawing.lib_id == "power:PWR_FLAG"
            ref = f"#{'FLG' if flag else 'PWR'}{self.power_count:03}"
            value = "PWR_FLAG" if flag else escape(s.net)
            if not flag:
                self.names[s.net] = escape(s.net)
            own = self._uuid("power", where)
            rows = [("Reference", ref, None), ("Value", value, s.texts[0])]
            fields: dict[str, str] = {"Footprint": "", "Datasheet": "", "Description": ""}
        else:
            ref = part.ref
            own = self._uuid("part", ref, s.unit)
            rows = [("Reference", ref, s.texts[0]), ("Value", part.value, s.texts[1])]
            fields = {"Footprint": self._footprint(part), "Datasheet": part.datasheet or "",
                      "Description": self._described(s.drawing)}  # fmt: skip
            if part.mpn:
                fields["MPN"] = part.mpn
            for key, value in sorted(part.fields.items()):
                if key not in fields and key not in ("Reference", "Value"):
                    fields[key] = value
            first = min(self.circuit.drawings[ref].units)
            if s.unit == first or ref not in self.links:
                sheet = path.split("/", 2)[2] if path.count("/") > 1 else ""
                self.links[ref] = ("/" + "/".join(filter(None, (sheet, own))), prefix, own)
        made = n("symbol", n("lib_id", s.drawing.lib_id), n("at", x, y, s.rotation))
        if s.mirror:
            made.append(n("mirror", Raw("y")))
        dnp = bool(part and part.dnp)
        made += [
            n("unit", Raw(str(s.unit))), n("exclude_from_sim", Raw("no")), n("in_bom", Raw("yes")),
            n("on_board", Raw("yes")), n("dnp", Raw("yes" if dnp else "no")), n("uuid", own),
        ]  # fmt: skip
        for key, value, text in rows:
            made.append(self._field(spread, s, key, value, text))
        for key, value in fields.items():
            made.append(n("property", key, value, n("at", x, y, 0), _hidden()))
        numbers = dict.fromkeys(p.number for u in s.drawing.units.values() for p in u.leads)
        made += [n("pin", number, self._id("pin", own, number)) for number in numbers]
        made.append(
            n("instances", n("project", self.name, n("path", path, n("reference", ref),
                                                     n("unit", Raw(str(s.unit))))))
        )  # fmt: skip
        return made

    @staticmethod
    def _described(drawing: Drawing) -> str:
        found = (
            i for i in drawing.tree if isinstance(i, list) and i[:2] == ["property", "Description"]
        )
        item = next(found, None)
        return item[2] if item else ""

    def _footprint(self, part: Part) -> str:
        """A part without a library footprint, like a wire link, is on the board under its value."""
        if part.footprint or self.design.board is None or part.placement is None:
            return part.footprint or ""
        return f"freppy:{part.value or part.ref}"

    def _field(self, spread: Spread, s: Placed, key: str, value: str, text) -> list:
        if text is None:
            return n("property", key, value, n("at", *self._at(spread, s.x, s.y), 0), _hidden())
        upright = s.rotation % 180 == 90
        # KiCad turns a field with its symbol, so its stored side can be the opposite one.
        way = turn(*((0, -1) if upright else (1, 0)), s.rotation, s.mirror)
        align = text.align
        if way[0] < 0:
            align = {"left": "right", "right": "left"}.get(align, align)
        effects = _font()
        if align != "center":
            effects.append(n("justify", Raw(align)))
        return n("property", key, value, n("at", *self._at(spread, text.x, text.y), 90 if upright else 0),
                 effects)  # fmt: skip


__all__ = ["OWN", "Page", "Schematic", "draw", "escape", "natural", "safe_name"]
