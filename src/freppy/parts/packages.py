from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Pad
from .errors import PartError

SMD = ["F.Cu", "F.Mask", "F.Paste"]
THROUGH = ["*.Cu", "*.Mask"]
MIN_COPPER_GAP = 0.05
_BGA_ROWS = "ABCDEFGHJKLMNPRTUVWY"


@dataclass(frozen=True)
class Need:
    """One dimension a package needs, with the wording shown to the reader of the datasheet."""

    name: str
    meaning: str
    low: float
    high: float


_PITCH = Need("pitch", "distance between centres of adjacent pins in a row", 0.2, 5.08)
_LENGTH = Need(
    "pad_length", "land pattern: pad size pointing away from the package body", 0.1, 10
)
_WIDTH = Need("pad_width", "land pattern: pad size along the row of pins", 0.1, 10)
_SPAN = Need(
    "pad_span",
    "land pattern: distance between the centres of opposite pad rows (left to right), often drawn "
    "between the centre lines of the end pads",
    0.2, 60,
)  # fmt: skip
_SPAN_OUT = Need(
    "pad_span_outer", "land pattern: distance between the outer ends of opposite pads", 0.3, 65
)
_SPAN_IN = Need(
    "pad_span_inner", "land pattern: gap between the inner ends of opposite pads", 0.1, 55
)
_BODY_L = Need("body_length", "package body size along the left pin row, without leads", 0.2, 60)
_BODY_W = Need("body_width", "package body size across it, without leads", 0.2, 60)
_EP_W = Need("thermal_width", "land pattern: size of the large central pad, left to right; a square "
             "sign before one number gives both of its sides", 0.2, 40)
_EP_L = Need("thermal_length", "land pattern: size of the large central pad, top to bottom; a square "
             "sign before one number gives both of its sides", 0.2, 40)

_ROW_OUT = Need(
    "row_outer",
    "land pattern: distance between the outer edges of pads 1 and 2, along their row", 0.5, 20
)
_ROW_HALF = Need(
    "row_half",
    "land pattern: distance from the centre line of the footprint to pad 1 or 2 along their row, "
    "whether it ends at the middle or the far edge of the pad",
    0.25, 10,
)  # fmt: skip

_SPANS = (_SPAN, _SPAN_OUT, _SPAN_IN)


@dataclass(frozen=True)
class Package:
    text: str
    family: str
    pins: int | None = None
    thermal: bool | None = None
    needs: tuple[Need, ...] = ()
    optional: tuple[Need, ...] = ()


_FAMILIES = [
    ("sot223", r"SOT-?223(?:-?(?P<n>4))?"),
    ("sot", r"(?:T?SOT-?23|SOT-?323|SOT-?353|SOT-?363|SC-?70|SC-?59|SOT-?5[26]3)(?:-?(?P<n>\d))?"),
    ("dual", r"(?:[A-Z]*(?:SOIC|SSOP|SOP|MSOP|VSSOP)|SO)-?(?P<n>\d+)?"),
    ("dfn", r"(?:[A-Z]*(?:DFN|SON))-?(?P<n>\d+)?"),
    ("qfn", r"(?:[A-Z]*(?:QFN|LCC|MLF))-?(?P<n>\d+)?"),
    ("qfp", r"(?:[A-Z]*QFP)-?(?P<n>\d+)?"),
    ("bga", r"(?:[A-Z]*(?:BGA|CSP))-?(?P<n>\d+)?"),
    ("header", r"(?:PIN ?HEADER|HEADER)[-_ ]?(?:(?P<r>\d+)X)?(?P<c>\d+)?"),
    ("chip", r"(?P<chip>01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)|CHIP"),
]
_FIXED = {
    "SOT23": 3, "TSOT23": 3, "SOT323": 3, "SC70": 3, "SC59": 3, "SOT523": 3, "SOT353": 5,
    "SOT363": 6, "SOT563": 6,
}  # fmt: skip


def parse_package(text: str) -> Package:
    raw = re.sub(r"\s+", " ", text.strip().upper())
    for family, pattern in _FAMILIES:
        m = re.match(rf"(?:{pattern})(?![A-Z0-9])", raw)
        if m:
            break
    else:
        raise PartError(f"package {text[:60]!r} is not one of the supported families")
    groups = m.groupdict()
    count = int(groups["n"]) if groups.get("n") else None
    thermal: bool | None = bool(re.search(r"\dEP|[-_ ]EP\b|POWERPAD|HTSSOP|HSOP|HVQFN", raw))
    body = (_BODY_L, _BODY_W)
    rows = (_PITCH, _LENGTH, _WIDTH, *body)
    if family == "sot":
        count = count or _FIXED.get(re.sub(r"[^A-Z0-9]", "", m[0]))
        thermal = False
        if count not in (3, 5, 6, 8):
            raise PartError(f"{text[:60]!r}: say how many pins, for example SOT-23-5")
        needs, optional = rows, _SPANS
        if count == 3:
            pitch = Need("pitch", "distance between the centres of pins 1 and 2 (often called e1, "
                         "not the half value e)", 0.2, 5.08)  # fmt: skip
            needs, optional = (pitch, *rows[1:]), (*_SPANS, _ROW_OUT, _ROW_HALF)
    elif family == "sot223":
        count, thermal = 4, False
        needs = (
            *rows,
            Need("tab_length", "land pattern: tab pad size pointing away from the body", 0.3, 10),
            Need("tab_width", "land pattern: tab pad size along the body", 0.5, 12),
        )
        optional = _SPANS
    elif family in ("dual", "dfn"):
        needs, optional = rows, (*_SPANS, _EP_W, _EP_L)
        if family == "dfn":
            thermal = thermal or None
    elif family in ("qfn", "qfp"):
        needs, optional = rows, (*_SPANS, _EP_W, _EP_L)
        if family == "qfn":
            thermal = thermal or None
    elif family == "chip":
        count, thermal = 2, False
        needs, optional = (_LENGTH, _WIDTH, *body), _SPANS
    elif family == "bga":
        thermal = False
        needs = (
            _PITCH,
            Need("pad_diameter", "land pattern: diameter of the copper pad on the board", 0.1, 2),
            *body,
        )
        optional = ()
    else:
        thermal = False
        count = int(groups["c"]) * int(groups["r"] or 1) if groups.get("c") else None
        needs = (
            _PITCH,
            Need("pad_diameter", "diameter of the copper pad on the board", 0.4, 6),
            Need("drill", "recommended finished hole diameter in the board", 0.2, 5),
        )
        optional = ()
    if count is not None and not 1 < count <= 2000 and family != "header":
        raise PartError(f"{text[:60]!r}: impossible pin count {count}")
    return Package(text.strip()[:80], family, count, thermal, needs, optional)


def header_rows(package: Package) -> int:
    m = re.search(r"(\d+)X\d+", package.text.upper())
    return int(m[1]) if m else 1


def _smd(number: object, x: float, y: float, width: float, height: float) -> Pad:
    return Pad(ref="", number=str(number), x=_r(x), y=_r(y), width=_r(width), height=_r(height),
               layers=list(SMD))  # fmt: skip


def _r(value: float) -> float:
    return round(value, 6) + 0.0


def _span(dims: dict[str, float]) -> float:
    length = dims["pad_length"]
    extra = {"pad_span": 0.0, "pad_span_outer": -length, "pad_span_inner": length}
    found = {k: dims[k] + v for k, v in extra.items() if k in dims}
    if not found:
        raise PartError("missing dimensions: pad_span (or pad_span_outer or pad_span_inner)")
    if max(found.values()) - min(found.values()) > 0.06:
        text = ", ".join(f"{k} gives {v:.3f}" for k, v in found.items())
        raise PartError(f"pad spans disagree about the distance between rows: {text}")
    return next(iter(found.values()))


def _land_pitch(dims: dict[str, float]) -> float:
    """The distance between pads 1 and 2; some land patterns print only their outer edges."""
    pitch, width = dims["pitch"], dims["pad_width"]
    found = [dims["row_outer"] - width] if "row_outer" in dims else []
    if half := dims.get("row_half"):
        # The end of this arrow is easy to misread, so the lead pitch decides between the two.
        ends = [v for v in (2 * half, 2 * half - width) if abs(v - pitch) <= 0.2]
        found.append(ends[0] if len(ends) == 1 else 0.0)
    if not found:
        return pitch
    if max(found) - min(found) > 0.06 or abs(found[0] - pitch) > 0.2:
        raise PartError(f"the land pattern does not place pads 1 and 2 near the {pitch:g} mm pitch")
    return found[0]


def _column(numbers: range, x: float, pitch: float, length: float, width: float, down: bool):
    """A vertical row of pads centred on y = 0. Pads are `length` wide in x."""
    middle = (len(numbers) - 1) / 2
    for i, n in enumerate(numbers):
        y = (i - middle) * pitch
        yield _smd(n, x, y if down else -y, length, width)


def _thermal(package: Package, dims: dict[str, float], number: int) -> list[Pad]:
    have = [k for k in ("thermal_width", "thermal_length") if k in dims]
    if len(have) == 2:
        if package.thermal is False:
            raise PartError(f"{package.text} has no thermal pad, but the reading gives its size")
        return [_smd(number, 0, 0, dims["thermal_width"], dims["thermal_length"])]
    if have or package.thermal:
        missing = {"thermal_width", "thermal_length"} - set(have)
        raise PartError(f"missing dimensions: {', '.join(sorted(missing))}")
    return []


def _dual(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    if count % 2:
        raise PartError(f"{package.text}: two equal rows need an even pin count, got {count}")
    half, x = count // 2, _span(dims) / 2
    size = dims["pitch"], dims["pad_length"], dims["pad_width"]
    return [
        *_column(range(1, half + 1), -x, *size, True),
        *_column(range(half + 1, count + 1), x, *size, False),
        *_thermal(package, dims, count + 1),
    ]


def _quad(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    if count % 4:
        raise PartError(
            f"{package.text}: four equal sides need a multiple of 4 pins, got {count}"
        )
    side = count // 4
    if abs(dims["body_length"] - dims["body_width"]) > 0.2:
        raise PartError(f"{package.text}: a body that is not square may have unequal sides")
    x = y = _span(dims) / 2
    pitch, length, width = dims["pitch"], dims["pad_length"], dims["pad_width"]
    middle = (side - 1) / 2
    pads = [*_column(range(1, side + 1), -x, pitch, length, width, True)]
    pads += [_smd(side + 1 + i, (i - middle) * pitch, y, width, length) for i in range(side)]
    pads += _column(range(2 * side + 1, 3 * side + 1), x, pitch, length, width, False)
    pads += [_smd(3 * side + 1 + i, (middle - i) * pitch, -y, width, length) for i in range(side)]
    return pads + _thermal(package, dims, count + 1)


def _sot(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    pitch, length, width = dims["pitch"], dims["pad_length"], dims["pad_width"]
    x = _span(dims) / 2
    if count == 3:
        pitch = _land_pitch(dims)
        left = [_smd(1, -x, -pitch / 2, length, width), _smd(2, -x, pitch / 2, length, width)]
        return [*left, _smd(3, x, 0, length, width)]
    if count == 5:
        right = [_smd(4, x, pitch, length, width), _smd(5, x, -pitch, length, width)]
        return [*_column(range(1, 4), -x, pitch, length, width, True), *right]
    return _dual(package, dims, count)


def _sot223(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    x = _span(dims) / 2
    left = _column(range(1, 4), -x, dims["pitch"], dims["pad_length"], dims["pad_width"], True)
    return [*left, _smd(4, x, 0, dims["tab_length"], dims["tab_width"])]


def _chip(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    x = _span(dims) / 2
    return [_smd(n, s * x, 0, dims["pad_length"], dims["pad_width"]) for n, s in ((1, -1), (2, 1))]


def ball_position(name: str) -> tuple[int, int] | None:
    """Row and column, from 0, of a ball such as `AB12`."""
    m = re.fullmatch(r"([A-Z]{1,2})([1-9]\d?)", name)
    if not m or any(c not in _BGA_ROWS for c in m[1]):
        return None
    row = 0
    for letter in m[1]:
        row = row * len(_BGA_ROWS) + _BGA_ROWS.index(letter) + 1
    return row - 1, int(m[2]) - 1


def _bga(dims: dict[str, float], balls: list[str]) -> list[Pad]:
    places = {b: ball_position(b) for b in balls}
    if wrong := [b for b, p in places.items() if p is None]:
        raise PartError(f"not BGA ball names: {', '.join(wrong[:5])}")
    rows = max(p[0] for p in places.values()) + 1
    cols = max(p[1] for p in places.values()) + 1
    pitch, size = dims["pitch"], dims["pad_diameter"]
    pads = []
    for name, (row, col) in sorted(places.items(), key=lambda item: item[1]):
        pad = _smd(name, (col - (cols - 1) / 2) * pitch, (row - (rows - 1) / 2) * pitch, size, size)
        pad.shape, pad.corner = "circle", _r(size / 2)
        pads.append(pad)
    return pads


def _header(package: Package, dims: dict[str, float], count: int) -> list[Pad]:
    across = header_rows(package)
    if count % across:
        raise PartError(f"{package.text}: {count} pins do not fill {across} rows")
    size, drill = dims["pad_diameter"], dims["drill"]
    if size - drill < 0.1:
        raise PartError(f"pad diameter {size:g} leaves no copper around a {drill:g} mm drill")
    pads = []
    for i in range(count):
        pads.append(
            Pad(ref="", number=str(i + 1), x=_r(i % across * dims["pitch"]),
                y=_r(i // across * dims["pitch"]), width=size, height=size,
                shape="rect" if i == 0 else "circle", corner=0 if i == 0 else _r(size / 2),
                layers=list(THROUGH), drill=drill)
        )  # fmt: skip
    return pads


def generate(package: Package, dims: dict[str, float], count: int, balls: list[str]) -> list[Pad]:
    """Pads from dimensions in millimetres. Raises PartError when they do not fit together."""
    if missing := [n.name for n in package.needs if n.name not in dims]:
        raise PartError(f"missing dimensions: {', '.join(missing)}")
    for need in (*package.needs, *package.optional):
        value = dims.get(need.name)
        if value is not None and not need.low <= value <= need.high:
            raise PartError(
                f"{need.name} = {value:g} mm is outside {need.low:g} to {need.high:g} mm; "
                "wrong unit or wrong dimension"
            )
    if package.family == "bga":
        pads = _bga(dims, balls)
    else:
        make = {"dual": _dual, "dfn": _dual, "qfn": _quad, "qfp": _quad, "sot": _sot,
                "sot223": _sot223, "chip": _chip, "header": _header}  # fmt: skip
        pads = make[package.family](package, dims, count)
    _check(package, dims, pads)
    return pads


def _check(package: Package, dims: dict[str, float], pads: list[Pad]) -> None:
    for i, a in enumerate(pads):
        for b in pads[i + 1 :]:
            dx = abs(a.x - b.x) - (a.width + b.width) / 2
            dy = abs(a.y - b.y) - (a.height + b.height) / 2
            if a.corner and b.corner:
                gap = ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5 - a.corner - b.corner
            else:
                gap = max(dx, dy)
            if gap < MIN_COPPER_GAP - 1e-9:
                raise PartError(
                    f"pads {a.number} and {b.number} would be {gap:.3f} mm apart; "
                    "the dimensions do not belong together"
                )
    if package.family == "header":
        return
    along, across = dims["body_length"], dims["body_width"]
    # Body sizes come with tolerances, so the tests are one-sided and leave room.
    if package.family == "chip":
        reach = max(p.x + p.width / 2 for p in pads) * 2
        # A chip lies along x, its longer side.
        longest = max(along, across)
        if not longest * 0.8 <= reach <= longest * 2.5 + 0.5:
            raise PartError(f"pads reach {reach:.2f} mm for a {longest:g} mm body")
        return
    if package.family == "bga":
        rows = max(p.y for p in pads) - min(p.y for p in pads)
        cols = max(p.x for p in pads) - min(p.x for p in pads)
        if not (rows < along and cols < across or rows < across and cols < along):
            raise PartError(
                f"a {cols:.2f} x {rows:.2f} mm ball field does not fit a "
                f"{across:g} x {along:g} mm body"
            )
        return
    leads = pads[:-1] if "thermal_width" in dims else pads
    left = [p.y for p in leads if p.x == min(q.x for q in leads)]
    row = max(left) - min(left)
    if row >= along:
        raise PartError(
            f"pitch x pins gives a {row:.2f} mm row, longer than the {along:g} mm body"
        )
    if package.family.startswith("sot") and row < along * 0.5:
        raise PartError(
            f"pitch x pins gives a {row:.2f} mm row, too short for a {along:g} mm body; "
            "the half pitch may have been read"
        )
    reach = max(p.x + p.width / 2 for p in leads) - min(p.x - p.width / 2 for p in leads)
    # Bent leads end outside the body; leadless pads end near its edge.
    beyond = -0.3 if package.family in ("qfn", "dfn") else 0.5
    if not across + beyond <= reach <= across + 7:
        raise PartError(
            f"pads reach {reach:.2f} mm across, which does not match a {across:g} mm wide body"
        )
