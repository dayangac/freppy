from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache

from ...author.symbols import SymbolError, _symbols, load_symbol, search_symbols
from ...export.sexpr import Raw, n, node, nodes, parse
from ...models import Part

GRID = 1.27
OWN = "freppy"
BRIDGE = "Jumper:Jumper_2_Bridged"
_UNIT = re.compile(r"_(\d+)_(\d+)$")
_GENERIC = {
    "R": ["Device:R"],
    "C": ["Device:C", "Device:C_Polarized"],
    "L": ["Device:L", "Device:L_Coupled"],
    "FB": ["Device:FerriteBead"],
    "D": ["Device:D", "Device:LED", "Device:D_Schottky", "Device:D_Zener", "Device:D_TVS"],
    "LED": ["Device:LED"],
    "F": ["Device:Fuse", "Device:Polyfuse"],
    "RV": ["Device:R_Potentiometer"],
    "RT": ["Device:Thermistor", "Device:Thermistor_NTC"],
    "Y": ["Device:Crystal", "Device:Crystal_GND24", "Device:Crystal_GND23", "Device:Crystal_GND2"],
    "X": ["Device:Crystal", "Device:Crystal_GND24", "Device:Crystal_GND23", "Device:Crystal_GND2"],
    "BT": ["Device:Battery_Cell", "Device:Battery"],
    "SW": ["Switch:SW_Push", "Switch:SW_SPST", "Switch:SW_SPDT", "Switch:SW_Push_Dual"],
    "S": ["Switch:SW_Push", "Switch:SW_SPST", "Switch:SW_SPDT"],
    "TP": ["Connector:TestPoint"],
    "H": ["Mechanical:MountingHole", "Mechanical:MountingHole_Pad"],
    "MH": ["Mechanical:MountingHole", "Mechanical:MountingHole_Pad"],
    "FID": ["Mechanical:Fiducial"],
    "JP": ["Jumper:SolderJumper_2_Open", "Jumper:Jumper_2_Open", "Jumper:SolderJumper_3_Open"],
    "LS": ["Device:Speaker"],
    "BZ": ["Device:Buzzer"],
    "M": ["Motor:Motor_DC"],
}
_HINTS = [
    (re.compile(r"LED", re.IGNORECASE), "Device:LED"),
    (re.compile(r"photores|LDR", re.IGNORECASE), "Device:R_Photo"),
    (re.compile(r"schottky|SS\d\d|B5819|1N58", re.IGNORECASE), "Device:D_Schottky"),
    (re.compile(r"zener|BZX", re.IGNORECASE), "Device:D_Zener"),
    (re.compile(r"CP_|polari[sz]ed|tantal|electrolyt", re.IGNORECASE), "Device:C_Polarized"),
]


@dataclass(frozen=True)
class Lead:
    """A pin as drawn. x, y in mm on the page with y down, before the symbol is turned."""

    number: str
    name: str
    etype: str
    x: float
    y: float
    out: tuple[int, int]
    length: float
    hidden: bool = False


@dataclass
class Unit:
    leads: list[Lead]
    # x0, y0, x1, y1 of the drawing without its pins.
    body: tuple[float, float, float, float]
    numbers_shown: bool = True
    # The body cut back to the roots of the pins, then the shapes that reach beyond that.
    solids: list[tuple[float, float, float, float]] = field(default_factory=list)


@dataclass
class Drawing:
    """A library symbol ready to embed. `own` means it lives in the project's own library."""

    lib_id: str
    tree: list
    units: dict[int, Unit]
    own: bool = False
    power: bool = False
    notes: list[str] = field(default_factory=list)


def _text(source: str) -> list:
    path, start, end, _ = _symbols()[source]
    text = path.read_text(encoding="utf-8", errors="replace")[start:end].rstrip()
    try:
        return parse(text)
    except ValueError:
        return parse(text[: text.rfind(")")])


@lru_cache(maxsize=256)
def _flat(source: str) -> list:
    """The symbol with everything it inherits, as KiCad embeds it in a sheet."""
    table = _symbols()
    if source not in table:
        raise SymbolError(f"no symbol {source[:120]!r} in the installed libraries")
    own = _text(source)
    base = node(own, "extends")
    if base is None:
        return own
    library, _, name = source.partition(":")
    if len(base) < 2 or base[1] == name:
        raise SymbolError(f"{source} extends itself")
    tree = copy.deepcopy(_flat(f"{library}:{base[1]}"))
    tree[1] = name
    for unit in nodes(tree, "symbol"):
        if m := _UNIT.search(unit[1]):
            unit[1] = name + m[0]
    # A flag that the child sets wins, and so does each of its fields.
    for item in own[2:]:
        if not isinstance(item, list) or item[0] == "extends":
            continue
        same = next(
            (i for i, old in enumerate(tree)
             if isinstance(old, list) and old[0] == item[0]
             and (item[0] != "property" or old[1] == item[1])),
            None,
        )  # fmt: skip
        if same is not None:
            tree[same] = copy.deepcopy(item)
        else:
            last = max((i for i, o in enumerate(tree) if isinstance(o, list) and o[0] == "property"),
                       default=1)  # fmt: skip
            tree.insert(last + 1, copy.deepcopy(item))
    return tree


def _is_hidden(item: list) -> bool:
    hide = node(item, "hide")
    return bool(hide and hide[1:2] == ["yes"]) or "hide" in item


def _points(shape: list):
    kind = shape[0]
    if kind == "circle":
        cx, cy = map(float, node(shape, "center")[1:3])
        r = float(node(shape, "radius")[1])
        yield from ((cx - r, cy - r), (cx + r, cy + r))
    elif kind in ("rectangle", "arc"):
        for name in ("start", "mid", "end"):
            if p := node(shape, name):
                yield float(p[1]), float(p[2])
    elif kind in ("polyline", "bezier"):
        for p in nodes(node(shape, "pts") or [], "xy"):
            yield float(p[1]), float(p[2])
    elif kind == "text":
        at = node(shape, "at")
        wide = 0.5 * len(str(shape[1]))
        yield float(at[1]) - wide, float(at[2]) - 0.7
        yield float(at[1]) + wide, float(at[2]) + 0.7


def read_units(tree: list) -> dict[int, Unit]:
    shared: tuple[list, list] = ([], [])
    found: dict[int, tuple[list, list]] = {}
    names = node(tree, "pin_names")
    numbers = node(tree, "pin_numbers")
    names_hidden = bool(names and _is_hidden(names))
    for part in nodes(tree, "symbol"):
        m = _UNIT.search(part[1])
        unit, style = (int(m[1]), int(m[2])) if m else (1, 1)
        if style > 1:
            continue
        points, leads = shared if unit == 0 else found.setdefault(unit, ([], []))
        for item in part[2:]:
            if not isinstance(item, list):
                continue
            if item[0] == "pin":
                at = node(item, "at")
                angle = int(float(at[3])) % 360 if len(at) > 3 else 0
                out = {0: (-1, 0), 90: (0, 1), 180: (1, 0), 270: (0, -1)}[angle]
                length = node(item, "length")
                name = node(item, "name")
                leads.append(
                    Lead(
                        number=str(node(item, "number")[1]),
                        name="" if names_hidden or not name else str(name[1]).replace("~", "", 1)
                        if name and name[1] == "~" else str(name[1]),
                        etype=str(item[1]),
                        x=float(at[1]), y=-float(at[2]), out=out,
                        length=float(length[1]) if length else 2.54,
                        hidden=_is_hidden(item),
                    )
                )  # fmt: skip
            else:
                if own := [(x, -y) for x, y in _points(item)]:
                    points.append(own)
    units = {}
    for unit in sorted(found) or [1]:
        points, leads = found.get(unit, ([], []))
        points, leads = points + shared[0], leads + shared[1]
        ends = [(p.x - p.out[0] * p.length, p.y - p.out[1] * p.length) for p in leads]
        body = _around([p for shape in points for p in shape] or ends or [(0.0, 0.0)])
        core = list(body)
        for p, (x, y) in zip(leads, ends, strict=True):
            # A wire must be able to leave the pin sideways.
            least = 0.65 * GRID
            if p.length < least:
                x, y = p.x - p.out[0] * least, p.y - p.out[1] * least
            for axis, root in ((0, x), (1, y)):
                if p.out[axis] < 0:
                    core[axis] = max(core[axis], min(root, body[axis + 2]))
                elif p.out[axis] > 0:
                    core[axis + 2] = min(core[axis + 2], max(root, body[axis]))
        solids = [tuple(core)] if core[0] <= core[2] and core[1] <= core[3] else []
        for shape in map(_around, points):
            if (shape[0] < core[0] - 0.01 or shape[1] < core[1] - 0.01
                    or shape[2] > core[2] + 0.01 or shape[3] > core[3] + 0.01):  # fmt: skip
                solids.append(shape)
        units[unit] = Unit(leads, body, not (numbers and _is_hidden(numbers)), solids or [body])
    return units


def _around(points: list) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]*", ref)[0].upper()


def _candidates(part: Part) -> list[str]:
    table = _symbols()
    prefix, count = _prefix(part.ref), len(part.pins)
    said = f"{part.value} {part.footprint or ''}"
    found = [name for pattern, name in _HINTS if pattern.search(said)]
    found += _GENERIC.get(prefix, [])
    if prefix in ("J", "P", "CN", "CON", "X", "K") or re.match(r"Connector|TerminalBlock",
                                                              part.footprint or ""):  # fmt: skip
        named = any("Pin_" in p.name for p in part.pins)
        half = (count + 1) // 2
        if re.search(r"TerminalBlock", part.footprint or ""):
            found.append(f"Connector:Screw_Terminal_01x{count:02}")
        rows = [f"Conn_01x{count:02}", f"Conn_02x{half:02}_Odd_Even"]
        for row in rows if "2x" not in (part.footprint or "") else rows[::-1]:
            found += [f"Connector_Generic:{row}", f"Connector:{row}_Pin"]
        if not named:
            found.append(f"Connector_Generic:Conn_01x{max(count - 1, 1):02}")
    if prefix not in ("R", "C", "L", "FB", "TP", "H"):
        words = [_squash(w) for w in (part.mpn or "", part.value) if len(_squash(w)) > 3]
        for name in table:
            short = _squash(name.partition(":")[2])
            if any(short == w or (len(short) > 4 and w.startswith(short))
                   or (len(w) > 4 and short.startswith(w)) for w in words):  # fmt: skip
                found.append(name)
        if words:
            found += [h.source for h in search_symbols(f"{part.mpn or ''} {part.value}", 12)]
    return [name for name in dict.fromkeys(found) if name in table]


def _closeness(name: str, part: Part) -> int:
    short, words = _squash(name.partition(":")[2]), _squash(part.mpn or part.value)
    same = 0
    for a, b in zip(short, words, strict=False):
        if a != b:
            break
        same += 1
    return same if same > 2 else 0


@lru_cache(maxsize=4096)
def _known_pins(source: str) -> dict[str, tuple[str, str]]:
    return {
        p.number: ("" if p.name == p.number else p.name, p.etype) for p in load_symbol(source).pins
    }


def is_wire_link(part: Part) -> bool:
    """A wire over a one-layer board: two pads of one net."""
    nets = {p.net for p in part.pins}
    return _prefix(part.ref) == "W" and len(part.pins) == 2 and len(nets) == 1 and None not in nets


def find_symbol(part: Part) -> tuple[str, bool] | None:
    """The library symbol of this part, and whether it has every pin that the part has."""
    if part.lib_id and part.lib_id in _symbols():
        pins = _known_pins(part.lib_id)
        wanted = {p.number for p in part.pins}
        if pins.keys() <= wanted or not wanted:
            return part.lib_id, wanted <= pins.keys()
    if is_wire_link(part) and {p.number for p in part.pins} == {"1", "2"} and BRIDGE in _symbols():
        return BRIDGE, True
    ours = {p.number: ("" if p.name in ("~", p.number) else p.name, p.etype) for p in part.pins}
    best = None
    for rank, source in enumerate(_candidates(part)):
        try:
            theirs = _known_pins(source)
        except SymbolError:
            continue
        if bool(theirs) != bool(ours) or not theirs.keys() <= ours.keys():
            continue
        # Only a symbol whose pins say the same may stand for the part.
        wrong = sum(
            1 for k, (name, kind) in theirs.items()
            if name.split("/")[0] != ours[k][0].split("/")[0]
            or (kind != ours[k][1] and ours[k][1] != "unspecified")
        )  # fmt: skip
        extra = len(ours) - len(theirs)
        if wrong or extra > max(2, len(ours) // 4):
            continue
        key = (extra, -_closeness(source, part), rank)
        if best is None or key < best[0]:
            best = (key, source, extra == 0)
    return (best[1], best[2]) if best else None


def _stack_ok(units: dict[int, Unit], nets: dict[str, str | None]) -> bool:
    """Pins drawn on one spot are joined, so they must be on one net."""
    for unit in units.values():
        at: dict[tuple[float, float], set] = {}
        for p in unit.leads:
            at.setdefault((p.x, p.y), set()).add(nets.get(p.number))
        if any(len(s) > 1 for s in at.values()):
            return False
        if any(abs(v / GRID - round(v / GRID)) > 1e-3 for p in unit.leads for v in (p.x, p.y)):
            return False
    return True


def _rename(tree: list, name: str) -> None:
    tree[1] = name
    for unit in nodes(tree, "symbol"):
        if m := _UNIT.search(unit[1]):
            unit[1] = name + m[0]


def _pin_node(number: str, name: str, etype: str, x: float, y: float, angle: int) -> list:
    font = n("effects", n("font", n("size", GRID, GRID)))
    kinds = {
        "input", "output", "bidirectional", "tri_state", "passive", "free", "power_in",
        "power_out", "open_collector", "open_emitter", "no_connect",
    }  # fmt: skip
    return n(
        "pin", Raw(etype if etype in kinds else "unspecified"), Raw("line"),
        n("at", x, y, angle), n("length", 2.54),
        n("name", name or "~", copy.deepcopy(font)), n("number", number, font),
    )  # fmt: skip


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.+-]+", "_", text).strip("_")[:60] or "part"


def _with_extra(tree: list, part: Part, units: dict[int, Unit], name: str) -> list:
    """The library symbol with the pads that it does not know, at the foot of its first unit."""
    tree = copy.deepcopy(tree)
    _rename(tree, name)
    known = {p.number for u in units.values() for p in u.leads}
    first = units[min(units)]
    x = math.ceil(first.body[0] / 2.54) * 2.54
    low = max([first.body[3], *(p.y for p in first.leads)])
    target = next(u for u in nodes(tree, "symbol") if (m := _UNIT.search(u[1])) and m[1] != "0")
    taken = {p.x for p in first.leads if p.out == (0, 1)}
    for pin in part.pins:
        if pin.number in known:
            continue
        while round(x, 2) in {round(t, 2) for t in taken}:
            x += 2.54
        taken.add(x)
        y = -(math.floor(low / 2.54) * 2.54 + 2.54)
        long = first.body[3] + y
        made = _pin_node(pin.number, pin.name, pin.etype, x, y, 90)
        node(made, "length")[1] = round(-long, 4)
        target.append(made)
    return tree


def _box(part: Part, name: str) -> list:
    """A plain box for a part that no library symbol fits."""
    from ...checks.names import is_ground, is_ground_pin, supply

    sides: dict[str, list] = {"left": [], "right": [], "top": [], "bottom": []}
    loose = []
    for pin in part.pins:
        if is_ground(pin.net) or is_ground_pin(pin.name):
            sides["bottom"].append(pin)
        elif pin.etype in ("power_in", "power_out") and supply(pin.net)[0]:
            sides["top"].append(pin)
        elif pin.etype in ("output", "power_out", "open_collector", "open_emitter", "tri_state"):
            sides["right"].append(pin)
        elif pin.etype == "input":
            sides["left"].append(pin)
        else:
            loose.append(pin)
    if len(part.pins) <= 3:
        sides = {"left": list(part.pins), "right": [], "top": [], "bottom": []}
        loose = []
    for pin in loose:
        sides["left" if len(sides["left"]) <= len(sides["right"]) else "right"].append(pin)
    rows = max(len(sides["left"]), len(sides["right"]), 1)
    texts = {s: max([len(p.name) for p in pins], default=0) for s, pins in sides.items()}
    columns = max(len(sides["top"]), len(sides["bottom"]))
    wide = max((texts["left"] + texts["right"]) * 1.2 + 5, columns * 2.54 + 5, 10.16)
    half_w = math.ceil(wide / 2 / 2.54) * 2.54
    head = math.ceil((texts["top"] * 1.2 + 1) / 2.54) * 2.54 if sides["top"] else 0
    foot = math.ceil((texts["bottom"] * 1.2 + 1) / 2.54) * 2.54 if sides["bottom"] else 0
    high = rows * 2.54 + 2.54 + head + foot
    top = math.ceil(high / 2 / 2.54) * 2.54
    made = []
    for side, x, angle in (("left", -half_w - 2.54, 0), ("right", half_w + 2.54, 180)):
        for i, pin in enumerate(sides[side]):
            made.append(_pin_node(pin.number, pin.name, pin.etype, x,
                                  top - head - 2.54 - i * 2.54, angle))  # fmt: skip
    for side, y, angle in (("top", top + 2.54, 270), ("bottom", top - high - 2.54, 90)):
        start = -(len(sides[side]) // 2) * 2.54
        for i, pin in enumerate(sides[side]):
            made.append(_pin_node(pin.number, pin.name, pin.etype, start + i * 2.54, y, angle))
    font = n("effects", n("font", n("size", GRID, GRID)))
    hidden = n("effects", n("font", n("size", GRID, GRID)), n("hide", Raw("yes")))
    return n(
        "symbol", name, n("exclude_from_sim", Raw("no")), n("in_bom", Raw("yes")),
        n("on_board", Raw("yes")),
        n("property", "Reference", _prefix(part.ref) or "U", n("at", -half_w, top + 1.27, 0), font),
        n("property", "Value", name, n("at", half_w, top + 1.27, 0), copy.deepcopy(font)),
        n("property", "Footprint", "", n("at", 0, 0, 0), hidden),
        n("property", "Datasheet", "", n("at", 0, 0, 0), copy.deepcopy(hidden)),
        n("property", "Description", "", n("at", 0, 0, 0), copy.deepcopy(hidden)),
        n("symbol", f"{name}_1_1",
          n("rectangle", n("start", -half_w, top), n("end", half_w, top - high),
            n("stroke", n("width", 0.254), n("type", Raw("default"))),
            n("fill", n("type", Raw("background")))),
          *made),
        n("embedded_fonts", Raw("no")),
    )  # fmt: skip


def drawing_of(part: Part) -> Drawing:
    nets = {p.number: p.net for p in part.pins}
    name = f"{_safe(part.value or part.ref)}_{_safe(part.ref)}"
    if found := find_symbol(part):
        source, whole = found
        tree = _flat(source)
        units = read_units(tree)
        if _stack_ok(units, nets):
            if whole:
                return Drawing(source, tree, units)
            tree = _with_extra(tree, part, units, name)
            units = read_units(tree)
            if _stack_ok(units, nets):
                return Drawing(f"{OWN}:{name}", tree, units, own=True)
    tree = _box(part, name)
    return Drawing(f"{OWN}:{name}", tree, read_units(tree), own=True)


@lru_cache(maxsize=128)
def power_symbol(net: str, ground: bool, below: bool = False) -> Drawing:
    """KiCad takes the net's name from the value, so one symbol serves rails without their own."""
    known = f"power:{net}"
    if known not in _symbols():
        known = "power:GND" if ground else "power:-5V" if below else "power:VCC"
    if known not in _symbols():
        raise SymbolError("KiCad's power symbols are not installed")
    tree = _flat(known)
    return Drawing(known, tree, read_units(tree), power=True)


def flag_symbol() -> Drawing:
    tree = _flat("power:PWR_FLAG")
    return Drawing("power:PWR_FLAG", tree, read_units(tree), power=True)


__all__ = ["Drawing", "Lead", "Unit", "drawing_of", "find_symbol", "flag_symbol", "power_symbol"]
