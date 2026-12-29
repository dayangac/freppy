from __future__ import annotations

import ast
import inspect
import json
import math
import re
import sys
from pathlib import Path

from ..models import Pad, PartShape
from . import outline as o
from .kicad import pad_extent

INCH = 25.4
DATA = Path(__file__).with_name("legacy_parts.json")
_NEAR = 1e-6
_SAME = [
    {"vcc", "vdd", "v", "vin", "vplus", "power", "3v3", "5v", "vbat", "vm", "v1", "vs"},
    {"gnd", "ground", "vss", "g", "minus", "agnd", "pgnd", "ep"},
    {"in", "input"},
    {"out", "output", "o"},
    {"nc", "none", "noconnect"},
]


# Shapes are lists of ("rect", x0, y0, x1, y1), ("disc", x, y, r) or ("loop", points), plus z.
def _cube(x0, x1, y0, y1, z0, z1):
    return [(("rect", x0, y0, x1, y1), z0, z1)]


def _cylinder(x, y, z0, z1, r):
    return [(("disc", x, y, r), z0, z1)]


def _translate(part, dx, dy, dz):
    out = []
    for (kind, *v), z0, z1 in part:
        if kind == "rect":
            v = [v[0] + dx, v[1] + dy, v[2] + dx, v[3] + dy]
        elif kind == "disc":
            v = [v[0] + dx, v[1] + dy, v[2]]
        else:
            v = [[(x + dx, y + dy) for x, y in v[0]]]
        out.append(((kind, *v), z0 + dz, z1 + dz))
    return out


def _add(a, b):
    return [*(a if isinstance(a, list) else []), *(b if isinstance(b, list) else [])]


def _refuse(*_):
    raise NotImplementedError


SYMBOLIC = {
    "cube": _cube,
    "cylinder": _cylinder,
    "rectangle": lambda x0, x1, y0, y1: _cube(x0, x1, y0, y1, 0, 0),
    "circle": lambda x, y, r: _cylinder(x, y, 0, 0, r),
    "translate": _translate,
    "add": _add,
    "subtract": _refuse,
}


def load_library(source: Path) -> tuple[dict, dict[str, ast.ClassDef], str, list[str]]:
    text = source.read_text(encoding="utf-8")
    tree = ast.parse(text)
    tree.body = [
        n for n in tree.body
        if not (isinstance(n, ast.FunctionDef) and n.name in SYMBOLIC)
        and not isinstance(n, ast.If)
    ]
    # slide_switch reads these two as globals, which only the old main block set.
    space = {"__name__": "legacy_pcb", "zb": -0.06, "zt": 0, **SYMBOLIC}
    classes: dict[str, ast.ClassDef] = {}
    repeated = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and any(
            isinstance(b, ast.Name) and b.id == "part" for b in node.bases
        ):
            if node.name in classes and ast.dump(node) != ast.dump(classes[node.name]):
                repeated.append(node.name)
            classes[node.name] = node
    # Our own old source, run by a developer; nothing else imports this module.
    exec(compile(tree, str(source), "exec"), space)  # noqa: S102
    return space, classes, text, repeated


def _build(cls):
    known = {"zb": -0.06, "zt": 0, "rv": 0.016, "rp": 0.03, "value": ""}
    wanted = inspect.signature(cls.__init__).parameters
    return cls(**{k: v for k, v in known.items() if k in wanted})


def _covers(shape, x, y) -> bool:
    kind, *v = shape
    if kind == "rect":
        return v[0] - _NEAR <= x <= v[2] + _NEAR and v[1] - _NEAR <= y <= v[3] + _NEAR
    if kind == "disc":
        return math.dist(v[:2], (x, y)) <= v[2] + _NEAR
    return False


def _box(shape):
    kind, *v = shape
    if kind == "rect":
        return tuple(v)
    if kind == "disc":
        return v[0] - v[2], v[1] - v[2], v[0] + v[2], v[1] + v[2]
    return o.box(v[0])


def _overlap(a, b) -> bool:
    if a[0] == b[0] == "disc":
        return math.dist(a[1:3], b[1:3]) < a[3] + b[3] - _NEAR
    if a[0] == "disc":
        a, b = b, a
    if a[0] == "rect" and b[0] == "disc":
        x = min(max(b[1], a[1]), a[3])
        y = min(max(b[2], a[2]), a[4])
        return math.dist((x, y), b[1:3]) < b[3] - _NEAR
    p, q = _box(a), _box(b)
    return (
        min(p[2], q[2]) - max(p[0], q[0]) > _NEAR and min(p[3], q[3]) - max(p[1], q[1]) > _NEAR
    )


def _mm(value: float) -> float:
    return round(value * INCH, 6) + 0.0


def _loop(shape, x: float, y: float) -> o.Loop:
    """Outline in millimetres, y down, relative to a centre given in inches."""
    kind, *v = shape
    if kind == "disc":
        return o.circle((_mm(v[0] - x), _mm(y - v[1])), _mm(v[2]))
    points = v[0] if kind == "loop" else [(v[0], v[1]), (v[2], v[1]), (v[2], v[3]), (v[0], v[3])]
    return [(_mm(px - x), _mm(y - py)) for px, py in points]


def _pad(number: str, shapes: list, hole, bottom: bool) -> Pad:
    first = shapes[0]
    x0, y0, x1, y1 = _box(first)
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    mask = "*" if bottom else "F"
    pad = Pad(
        ref="",
        number=number,
        x=_mm(x),
        y=_mm(-y),
        width=_mm(x1 - x0),
        height=_mm(y1 - y0),
        shape="circle" if first[0] == "disc" else "rect",
        corner=_mm(first[3]) if first[0] == "disc" else 0,
        layers=[f"{mask}.Cu", f"{mask}.Mask"] + ([] if hole or bottom else ["F.Paste"]),
    )
    if len(shapes) > 1 or first[0] == "loop":
        pad.shape = "custom"
        pad.polygons = [_loop(s, x, y) for s in shapes]
    if hole:
        pad.drill = _mm(2 * hole[3])
        pad.drill_offset = (_mm(hole[1] - x), _mm(y - hole[2]))
    return pad


def _fab_logo(r=0.05) -> list:
    """The one part built by subtraction: a square with a slot running into a round hole."""
    d, end, h = 1.8 * r, 3.5 * r, r / 2
    a = math.asin(h / r)
    keyhole = [(-d, -d), (d, -d), (d, d), (-d, d), (-d, h)]
    keyhole += o.sweep_points((0, 0), r, math.pi - a, -(math.tau - 2 * a)) + [(-d, -h)]
    return [
        (("loop", keyhole), 0, 0),
        *_cube(d, end, -h, h, 0, 0),
        *_cylinder(end, 0, 0, 0, r),
        *_cylinder(-end, 0, 0, 0, r),
    ]


def comments(node: ast.ClassDef, lines: list[str]) -> tuple[str, dict[int, tuple[int, str]]]:
    """Description and, per pad index, the `# pin N: name` comment written above it."""
    body = [line.strip() for line in lines[node.lineno : node.end_lineno]]
    head = []
    for line in body:
        if not line.startswith("#"):
            break
        head.append(line.strip("# ").strip())
    found: dict[int, tuple[int, str]] = {}
    index, latest = 0, None
    for line in body:
        if m := re.match(r"#\s*(?:pin|pad)\s+(\d+)\s*:?\s*(.*)", line, re.IGNORECASE):
            latest = (int(m[1]), m[2].strip())
        elif line.startswith("self.pad.append"):
            index += 1
            if latest:
                found[index] = latest
            latest = None
    return " ".join(h for h in head if h), found


def _words(text: str) -> list[str]:
    text = text.lower().replace("+", "plus")
    return [w for w in (re.sub(r"[^a-z0-9]", "", t) for t in re.split(r"[\s/,()]+", text)) if w]


def _short_for(label: str, word: str) -> bool:
    """`clk` for `clock`, `rst` for `nreset`: same first letter, rest in order."""
    for start in (word, word.removeprefix("n")):
        rest = iter(start)
        if start[:1] == label[:1] and all(c in rest for c in label):
            return True
    return False


def _agree(comment: str, label: str) -> bool:
    a, b = _words(comment), _words(label)
    if not a or not b:
        return True
    # Joining the words of a list such as PB3/AIN1 would make almost anything match.
    if "/" not in comment and _short_for("".join(b), "".join(a)):
        return True
    return any(
        x.startswith(y) or x.endswith(y) or y.startswith(x) or _short_for(y, x)
        or any({x, y} <= group for group in _SAME)
        for x in a
        for y in b
    )


def split_label(text: str) -> tuple[int | None, str]:
    """`1 SDI`, `G 1` and `GND.` carry the pin number or a pin-1 dot next to the name."""
    words = re.sub(r"^(\d)(?=[A-Z]{3})", r"\1 ", text.replace("\n", " ")).split()
    numbers = [w for w in words if w.isdigit()]
    names = [w for w in words if not w.isdigit()]
    if len(numbers) == 1 and names:
        return int(numbers[0]), " ".join(names)
    if len(numbers) == 1:
        return int(numbers[0]), ""
    name = " ".join(words)
    if len(name) > 1 and (name.startswith(".") or name.endswith(".")):
        return 1, name.strip(".")
    return None, name


def convert(name: str, cls, node: ast.ClassDef, lines: list[str], source: str) -> dict:
    try:
        item = _build(cls)
        shape = item.shape
    except NotImplementedError:
        if name != "fab":
            raise
        item, shape = None, _fab_logo()
    return convert_item(name, item, shape, node, lines, source)


def convert_item(name: str, item, shape, node: ast.ClassDef, lines: list[str], source: str) -> dict:
    """`item` is one built part of the old library: its pads, labels and holes."""
    warnings: list[str] = []
    points = [(p.x, p.y) for p in item.pad[1:]] if item else []
    labels = item.labels if item else []
    holes = [h for h, *_ in getattr(item, "holes", None) or []]
    about, notes = comments(node, lines)

    prims = [(s, z0 < -1e-3) for s, z0, _ in shape]
    owner: dict[int, int] = {}
    lost = []
    for i, p in enumerate(points, 1):
        over = [k for k, (s, _) in enumerate(prims) if _covers(s, *p)]
        if not over:
            lost.append(i)
            continue
        # Prefer copper that is centred on the point over copper that merely reaches it.
        k = min(over, key=lambda k: (k in owner, math.dist(_centre(prims[k][0]), p)))
        if k in owner:
            other = owner[k]
            if math.dist(points[other - 1], p) > _NEAR:
                warnings.append(f"pads {other} and {i} share one piece of copper")
            continue
        owner[k] = i
    for i in lost:
        warnings.append(f"pad {i} has no copper in the source and is left out")

    groups: dict[int, list[int]] = {k: [k] for k in owner}
    loose = [k for k in range(len(prims)) if k not in owner]
    for k in list(loose):
        for lead, members in groups.items():
            if any(_overlap(prims[k][0], prims[m][0]) for m in members):
                members.append(k)
                loose.remove(k)
                break
    leads = list(groups)
    for n, a in enumerate(leads):
        for b in leads[n + 1 :]:
            if any(
                _overlap(prims[i][0], prims[j][0]) for i in groups[a] for j in groups[b]
            ):
                warnings.append(f"pads {owner[a]} and {owner[b]} overlap")

    # Screw terminals draw their drill as a second disc, which a union turns into copper.
    drawn = 0
    for members in groups.values():
        discs = [k for k in members if prims[k][0][0] == "disc"]
        if len(discs) == len(members) == 2:
            big, small = (prims[k][0] for k in sorted(discs, key=lambda k: -prims[k][0][3]))
            if math.dist(big[1:3], small[1:3]) < _NEAR and small[3] < big[3]:
                holes.append(small)
                members[:] = [k for k in members if prims[k][0] is big]
                drawn += 1
    if drawn:
        warnings.append(f"{drawn} holes are drawn as copper in the source; converted as drills")

    used: set[int] = set()
    top_only = False
    pads = []
    for lead, number in [(k, str(owner[k])) for k in sorted(owner, key=owner.get)] + [
        (k, "") for k in loose
    ]:
        shapes = [prims[k][0] for k in groups.get(lead, [lead])]
        inside = [
            h for h, spot in enumerate(holes)
            if h not in used and any(_covers(s, spot[1], spot[2]) for s in shapes)
        ]
        used.update(inside[:1])
        hole = holes[inside[0]] if inside else None
        top_only |= bool(hole) and not prims[lead][1]
        pads.append(_pad(number, shapes, hole, prims[lead][1] or bool(hole)))
    for h, (_, x, y, r) in enumerate(holes):
        if h not in used:
            size = _mm(2 * r)
            pads.append(
                Pad(ref="", number="", x=_mm(x), y=_mm(-y), width=size, height=size, corner=size/2,
                    shape="circle", layers=["*.Mask"], drill=size, plated=False)
            )
    if top_only:
        warnings.append("hole pads are drawn on the top only; converted as through both sides")
    if loose:
        warnings.append(f"{len(loose)} copper shapes have no pin and are unnumbered pads")
    if hasattr(item, "cutout"):
        warnings.append("the board cutout is not converted")

    names: dict[str, str] = {}
    for label in labels:
        if not points:
            break
        i = min(range(len(points)), key=lambda i: math.dist(points[i], (label.x, label.y))) + 1
        number, text = split_label(label.text)
        if str(i) in names:
            warnings.append(f"pad {i} has two labels, {names[str(i)]!r} and {text!r}")
            continue
        if number is not None and number != i:
            warnings.append(f"pad {i} is labelled as pin {number} ({label.text!r})")
        if text:
            names[str(i)] = text
    for i, (number, text) in notes.items():
        if text and str(i) not in names and i <= len(points):
            names[str(i)] = text
        if number != i:
            warnings.append(f"pad {i} is called pin {number} in the source comment")
        if (label := names.get(str(i))) and not _agree(text, label):
            warnings.append(f"pad {i}: source comment says {text!r}, label says {label!r}")
    if len(labels) not in (0, len(points)):
        warnings.append(f"{len(points)} pads but {len(labels)} labels")

    if pads:
        warnings.append("no courtyard in the source, pad extent plus 0.25 mm is used")
    result = PartShape(
        name=name,
        pads=pads,
        courtyard=pad_extent(pads, 0.25) if pads else [],
        pin_names=names,
        source=source,
        warnings=warnings,
    )
    return {"description": about, "shape": result.model_dump(exclude_defaults=True)}


def _centre(shape):
    x0, y0, x1, y1 = _box(shape)
    return (x0 + x1) / 2, (y0 + y1) / 2


def main(source: Path, target: Path = DATA) -> dict:
    """Run by hand: `python -m freppy.parts.convert_legacy legacy/pcb.py`."""
    space, classes, text, repeated = load_library(source)
    lines = text.splitlines()
    parts = {
        name: convert(name, space[name], node, lines, f"legacy:{name}")
        for name, node in classes.items()
    }
    for name in repeated:
        parts[name]["shape"].setdefault("warnings", []).append(
            "defined twice in the source; the last definition is used"
        )
    rows = ",\n".join(
        f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}"
        for k, v in sorted(parts.items())
    )
    target.write_text("{\n" + rows + "\n}\n", encoding="utf-8")
    return parts


if __name__ == "__main__":
    found = main(Path(sys.argv[1]))
    for part_name, entry in found.items():
        for warning in entry["shape"].get("warnings", []):
            print(f"{part_name}: {warning}")
    print(len(found), "parts")
