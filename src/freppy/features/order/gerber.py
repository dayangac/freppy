from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .area import Area, Blob, blob

MAX_BYTES = 200_000_000
CHORD = 0.0005
IDLE = "NonConductor"
_WORD = re.compile(r"([XYIJD])([+-]?\d+)")
_TOKENS = re.compile(r"%([^%]*)%|([^*%]*)\*")
_NUMBER = re.compile(r"\d+\.?\d*|\.\d+")


class GerberError(ValueError):
    """The file holds something that this reader does not know. It never guesses."""


@dataclass
class Gerber:
    blobs: list[Blob] = field(default_factory=list)
    attributes: dict[str, str] = field(default_factory=dict)
    # Part and pin that the file names for a flash, with its place.
    pins: list[tuple[str, str, float, float]] = field(default_factory=list)
    # Which of the blobs the file calls no conductor, such as text drawn in copper.
    idle: set[int] = field(default_factory=set)
    # Those of them that the board as freppy holds it does not have.
    text: list[Blob] = field(default_factory=list)

    @property
    def area(self) -> Area:
        return Area(self.blobs)


def _value(text: str, given: dict[int, float]) -> float:
    """A macro expression: numbers, $n, + - x / and brackets. No eval, files are untrusted."""
    tokens = re.findall(r"\$\d+|\d+\.?\d*|\.\d+|[-+xX/()]", text)
    if "".join(tokens) != text.replace(" ", ""):
        raise GerberError(f"macro expression {text[:40]!r}")
    at = 0

    def peek() -> str:
        return tokens[at] if at < len(tokens) else ""

    def take() -> str:
        nonlocal at
        at += 1
        return tokens[at - 1] if at <= len(tokens) else ""

    def atom(depth: int) -> float:
        t = take()
        if depth > 50:
            raise GerberError("macro expression is nested too deep")
        if t in ("-", "+"):
            return atom(depth + 1) * (-1 if t == "-" else 1)
        if t == "(":
            v = total(depth + 1)
            if take() != ")":
                raise GerberError("macro expression misses a bracket")
            return v
        if t.startswith("$"):
            return given.get(int(t[1:]), 0.0)
        if not _NUMBER.fullmatch(t):
            raise GerberError(f"macro expression {text[:40]!r}")
        return float(t)

    def product(depth: int) -> float:
        v = atom(depth)
        while peek() in ("x", "X", "/"):
            op, w = take(), atom(depth)
            if op == "/" and not w:
                raise GerberError("macro divides by zero")
            v = v / w if op == "/" else v * w
        return v

    def total(depth: int) -> float:
        v = product(depth)
        while peek() in ("+", "-"):
            v = v + product(depth) if take() == "+" else v - product(depth)
        return v

    found = total(0)
    if at != len(tokens):
        raise GerberError(f"macro expression {text[:40]!r}")
    return found


def _turned(points, degrees: float) -> np.ndarray:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    p = np.asarray(points, float).reshape(-1, 2)
    return np.column_stack([p[:, 0] * c - p[:, 1] * s, p[:, 0] * s + p[:, 1] * c])


def _rect(w: float, h: float, x: float = 0, y: float = 0) -> list:
    return [(x - w / 2, y - h / 2), (x + w / 2, y - h / 2), (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)]  # fmt: skip


def _macro(lines: list[str], params: list[float]) -> list[Blob]:
    given = dict(enumerate(params, 1))
    found = []
    for line in lines:
        if line.startswith("0"):
            continue
        if m := re.fullmatch(r"\$(\d+)=(.+)", line):
            given[int(m[1])] = _value(m[2], given)
            continue
        code, *rest = line.split(",")
        v = [_value(t, given) for t in rest]
        if code in ("1", "4", "5", "20", "21") and v and not v[0]:
            raise GerberError("a macro that clears copper")
        if code == "1" and len(v) in (4, 5):
            at = _turned([v[2:4]], v[4] if len(v) == 5 else 0)
            found.append(Blob(at, v[1] / 2))
        elif code == "4" and len(v) > 2 and len(v) == 2 * int(v[1]) + 5:
            found.append(Blob(_turned(v[2:-3], v[-1])))
        elif code == "5" and len(v) == 6 and v[1] >= 3:
            a = np.arange(int(v[1])) * 2 * math.pi / int(v[1])
            ring = np.column_stack([v[2] + v[4] / 2 * np.cos(a), v[3] + v[4] / 2 * np.sin(a)])
            found.append(Blob(_turned(ring, v[5])))
        elif code == "20" and len(v) == 7:
            (x0, y0), (x1, y1), w = v[2:4], v[4:6], v[1] / 2
            size = math.hypot(x1 - x0, y1 - y0)
            if size and w:
                nx, ny = -(y1 - y0) / size * w, (x1 - x0) / size * w
                box = [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)]  # fmt: skip
                found.append(Blob(_turned(box, v[6])))
        elif code == "21" and len(v) == 6:
            found.append(Blob(_turned(_rect(v[1], v[2], v[3], v[4]), v[5])))
        else:
            raise GerberError(f"macro shape {code[:10]!r}")
    return found


def _aperture(kind: str, v: list[float], macros: dict[str, list[str]]) -> list[Blob]:
    if kind in macros:
        return _macro(macros[kind], v)
    if len(v) > {"C": 1, "R": 2, "O": 2, "P": 3}.get(kind, 0):
        raise GerberError(f"aperture {kind[:20]!r} with a hole or of unknown shape")
    if kind == "C" and len(v) == 1:
        return [blob([(0, 0)], v[0] / 2)]
    if kind == "R" and len(v) == 2:
        return [blob(_rect(*v))]
    if kind == "O" and len(v) == 2:
        w, h = v
        r = min(v) / 2
        ends = [(-w / 2 + r, -h / 2 + r), (w / 2 - r, h / 2 - r)]
        return [blob(ends[:1] if w == h else ends, r)]
    if kind == "P" and len(v) in (2, 3):
        turn = v[2] if len(v) == 3 else 0
        a = np.arange(int(v[1])) * 2 * math.pi / int(v[1]) + math.radians(turn)
        return [blob(np.column_stack([np.cos(a), np.sin(a)]) * v[0] / 2)]
    raise GerberError(f"aperture {kind[:20]!r}")


def _arc(a, b, centre, clockwise: bool) -> list[tuple[float, float]]:
    """Points after `a` up to `b`."""
    cx, cy = centre
    r = math.hypot(a[0] - cx, a[1] - cy)
    if r < 1e-9:
        return [b]
    start, end = math.atan2(a[1] - cy, a[0] - cx), math.atan2(b[1] - cy, b[0] - cx)
    sweep = (start - end if clockwise else end - start) % (2 * math.pi)
    if math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-9:
        sweep = 2 * math.pi
    n = max(2, math.ceil(sweep / (2 * math.acos(max(-1, 1 - min(CHORD / r, 1))))))
    way = -1 if clockwise else 1
    middle = [start + way * sweep * i / n for i in range(1, n)]
    return [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in middle] + [b]


def _pin(word: str, now: tuple[str, str] | None) -> tuple[str, str] | None:
    if m := re.match(r"TO\.P,([^,]*),([^,]*)", word):
        return tuple(re.sub(r"\\u([0-9A-Fa-f]{4})", lambda u: chr(int(u[1], 16)), t)
                     for t in m.groups())  # fmt: skip
    return None if word in ("TD", "TD.P") else now


def _use(word: str, now: str) -> str:
    """What the copper is for, as the last attribute says."""
    if word.startswith("TA.AperFunction,"):
        return word.removeprefix("TA.AperFunction,")
    return "" if word in ("TD", "TD.AperFunction") else now


def read_gerber(text: str) -> Gerber:
    """The dark image of a Gerber file in millimetres, y down like a KiCad board."""
    if len(text) > MAX_BYTES:
        raise GerberError("the file is too large")
    out = Gerber()
    macros: dict[str, list[str]] = {}
    apertures: dict[int, tuple[str, list[float]]] = {}
    shapes: dict[int, list[Blob]] = {}
    unit, scale = None, None
    at, tool, mode, quadrant = (0.0, 0.0), None, 1, False
    region: list[list[tuple[float, float]]] | None = None
    ended, pin = False, None
    use, uses = "", {}
    clean = text.replace("\r", "").replace("\n", "")
    end = 0
    for m in _TOKENS.finditer(clean):
        if m.start() != end:
            raise GerberError(f"unreadable text {clean[end : end + 30]!r}")
        end = m.end()
        if ended:
            raise GerberError("text after the end of the file")
        if m[1] is not None:
            words = [w for w in m[1].split("*") if w]
            head = words[0] if words else ""
            if head.startswith("AM"):
                macros[head[2:]] = words[1:]
                continue
            for w in words:
                if w.startswith("TF"):
                    name, _, value = w[3:].partition(",")
                    out.attributes[name] = value
                elif w.startswith(("TA", "TO", "TD")):
                    pin, use = _pin(w, pin), _use(w, use)
                elif w == "LPD":
                    continue
                elif w == "LPC":
                    raise GerberError("cleared areas")
                elif w in ("MOMM", "MOIN"):
                    unit = 1.0 if w == "MOMM" else 25.4
                elif f := re.fullmatch(r"FSLAX\d(\d)Y\d(\d)", w):
                    if f[1] != f[2]:
                        raise GerberError("different formats for x and y")
                    scale = 10.0 ** -int(f[1])
                elif f := re.fullmatch(r"ADD(\d+)([A-Za-z_.$][\w.$-]*)(?:,(.*))?", w):
                    try:
                        sizes = [float(t) for t in (f[3] or "").split("X") if t]
                    except ValueError:
                        raise GerberError(f"aperture {w[:40]!r}") from None
                    apertures[int(f[1])] = f[2], sizes
                    uses[int(f[1])] = use
                else:
                    raise GerberError(f"command {w[:40]!r}")
            continue
        w = m[2]
        if w.startswith("G04"):
            # KiCad hides attributes in comments when X2 is off.
            if a := re.fullmatch(r"G04 #@! TF\.(\w+),(.*)", w):
                out.attributes[a[1]] = a[2]
            elif w.startswith("G04 #@! T"):
                pin, use = _pin(w[8:], pin), _use(w[8:], use)
            continue
        if not w:
            continue
        if w in ("M02", "M00"):
            ended = True
            continue
        while g := re.match(r"G(\d+)", w):
            code, w = int(g[1]), w[g.end() :]
            if code in (1, 2, 3):
                mode = code
            elif code == 36:
                region = []
            elif code == 37:
                if region is None:
                    raise GerberError("the end of a region without its start")
                first = len(out.blobs)
                out.blobs += [blob(loop[:-1] if loop[0] == loop[-1] else loop)
                              for loop in region if len(loop) > 3]  # fmt: skip
                if use == IDLE:
                    out.idle |= set(range(first, len(out.blobs)))
                region = None
            elif code == 75:
                quadrant = True
            elif code in (70, 71):
                unit = 25.4 if code == 70 else 1.0
            elif code not in (54, 90):
                raise GerberError(f"command G{code}")
        if not w:
            continue
        found = _WORD.findall(w)
        if "".join(a + b for a, b in found) != w:
            raise GerberError(f"command {w[:40]!r}")
        given = dict(found)
        code = int(given.get("D", -1))
        if code >= 10:
            if code not in apertures:
                raise GerberError(f"aperture D{code} is not defined")
            tool = code
            continue
        if unit is None or scale is None:
            raise GerberError("coordinates before unit and format")
        if code not in (1, 2, 3):
            raise GerberError("a coordinate without an operation")
        k = scale * unit
        to = (int(given["X"]) * k if "X" in given else at[0],
              -int(given["Y"]) * k if "Y" in given else at[1])  # fmt: skip
        if code == 2:
            if region is not None:
                region.append([to])
        elif code == 1:
            path = [to]
            if mode != 1:
                if not quadrant:
                    raise GerberError("an arc without G75")
                centre = at[0] + int(given.get("I", 0)) * k, at[1] - int(given.get("J", 0)) * k
                # The y axis is flipped, so the sense of turn is too.
                path = _arc(at, to, centre, clockwise=mode == 3)
            if region is not None:
                if not region:
                    region.append([at])
                region[-1] += path
            else:
                if tool is None:
                    raise GerberError("a line before any aperture")
                kind, sizes = apertures[tool]
                if kind != "C" or len(sizes) != 1:
                    raise GerberError(f"a line drawn with aperture {kind[:20]!r}")
                r = sizes[0] * unit / 2
                for a, b in zip([at, *path], path, strict=False):
                    if uses[tool] == IDLE:
                        out.idle.add(len(out.blobs))
                    out.blobs.append(blob([a] if a == b else [a, b], r))
        else:
            if tool is None:
                raise GerberError("a flash before any aperture")
            if tool not in shapes:
                kind, sizes = apertures[tool]
                # Macro sizes are in file units, y up.
                shapes[tool] = [
                    Blob(s.points * [unit, -unit], s.radius * unit)
                    for s in _aperture(kind, sizes, macros)
                ]
            out.blobs += [Blob(s.points + to, s.radius) for s in shapes[tool]]
            if pin:
                out.pins.append((*pin, *map(float, to)))
        at = to
    if not ended or end != len(clean):
        raise GerberError("the file ends early")
    return out


@dataclass(frozen=True)
class Hole:
    """`x2, y2` differ from `x, y` for a slot."""

    x: float
    y: float
    x2: float
    y2: float
    diameter: float
    plated: bool


def read_drill(text: str) -> list[Hole]:
    """Holes of an Excellon file with decimal coordinates, y down like a KiCad board."""
    unit = None
    tools: dict[int, tuple[float, bool]] = {}
    plated: bool | None = None
    tool, at, down, header, ended = None, (0.0, 0.0), False, True, False
    start = at
    found: list[Hole] = []

    def where(word: str) -> tuple[float, float]:
        m = re.fullmatch(r"(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?", word)
        if not m or not word or any(t and "." not in t for t in m.groups()):
            raise GerberError(f"drill coordinate {word[:40]!r}")
        x = float(m[1]) * unit if m[1] else at[0]
        return x, -float(m[2]) * unit if m[2] else at[1]

    for line in text.splitlines():
        w = line.strip()
        if m := re.search(r"TF\.FileFunction,(\w+)", w):
            if m[1] not in ("Plated", "NonPlated", "MixedPlating"):
                raise GerberError(f"holes of kind {m[1][:20]!r}")
            plated = {"Plated": True, "NonPlated": False}.get(m[1])
            continue
        if m := re.search(r"TA\.AperFunction,(Plated|NonPlated)", w):
            plated = m[1] == "Plated"
            continue
        if not w or w.startswith(";") or w in ("M48", "FMAT,2", "G90", "G05"):
            continue
        if ended:
            raise GerberError("text after the end of the drill file")
        if w == "M30":
            ended = True
        elif w in ("%", "M95"):
            header = False
        elif w in ("METRIC", "INCH", "METRIC,TZ", "INCH,TZ", "METRIC,LZ", "INCH,LZ"):
            unit = 1.0 if w.startswith("METRIC") else 25.4
        elif header and (m := re.fullmatch(r"T(\d+)C([\d.]+)", w)):
            if unit is None or plated is None:
                raise GerberError("a drill without unit or without plating")
            tools[int(m[1])] = float(m[2]) * unit, plated
        elif m := re.fullmatch(r"T(\d+)", w):
            if int(m[1]) and int(m[1]) not in tools:
                raise GerberError(f"drill {w} is not defined")
            tool = tools.get(int(m[1]))
        elif w == "M15":
            down = True
        elif w in ("M16", "M17"):
            down = False
        elif w.startswith("G00"):
            at = start = where(w[3:])
        elif tool is None:
            raise GerberError(f"drill command {w[:40]!r}")
        elif w.startswith("G01"):
            if not down:
                raise GerberError("a slot with the drill up")
            at = where(w[3:])
            found.append(Hole(*start, *at, *tool))
            start = at
        elif "G85" in w:
            a, b = w.split("G85", 1)
            start = at = where(a)
            at = where(b)
            found.append(Hole(*start, *at, *tool))
        else:
            at = where(w)
            found.append(Hole(*at, *at, *tool))
    if not ended:
        raise GerberError("the drill file ends early")
    return found
