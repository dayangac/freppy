from __future__ import annotations

from ....models import Pad
from ....parts import outline as o
from ..errors import ConvertError
from ..lands import NEAR, bare, land_of, merged, pad_regions, solid
from ..model import Component, identifier, plain
from ..triangles import triangles

INCH = 25.4
MAX_PIECES = 4000

# The old library has no polygon, so the file brings one.
_CONVEX = """def convex(points,z0,z1): # corners counter-clockwise, y up
   part = "(Z >= ("+str(z0)+")) & (Z <= ("+str(z1)+"))"
   for i in range(len(points)):
      (x0,y0),(x1,y1) = points[i-1],points[i]
      part += " & ((("+format(x1-x0,".9f")+")*(Y-("+format(y0,".9f")+"))-("+format(y1-y0,".9f")+")*(X-("+format(x0,".9f")+"))) >= -1e-9)"
   return "("+part+")"
"""


def _n(mm: float) -> str:
    text = f"{mm / INCH:.8f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


class _Pieces:
    """Calls that draw one pad, in inches with y up."""

    def __init__(self, z: str) -> None:
        self.z = z
        self.rows: list[str] = []
        self.convex = False

    def cube(self, x: float, y: float, width: float, height: float) -> None:
        w, h = width / 2, height / 2
        ends = ",".join(map(_n, (x - w, x + w, -y - h, -y + h)))
        self.rows.append(f"cube({ends},{self.z})")

    def disc(self, x: float, y: float, r: float) -> None:
        self.rows.append(f"cylinder({_n(x)},{_n(-y)},{self.z},{_n(r)})")

    def corners(self, points) -> None:
        up = [(x, -y) for x, y in points]
        if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(up, up[1:] + up[:1], strict=True)) < 0:
            up.reverse()
        self.convex = True
        text = ",".join(f"({_n(x)},{_n(y)})" for x, y in up)
        self.rows.append(f"convex([{text}],{self.z})")

    def box(self, x, y, width, height, corner, angle) -> None:
        square = min(angle % 90, 90 - angle % 90) < 1e-7
        if square and round(angle / 90) % 2:
            width, height = height, width
        w, h = width / 2, height / 2
        r = min(corner, w, h)

        def bar(bw, bh):
            if min(bw, bh) < NEAR:
                return
            if square:
                self.cube(x, y, bw, bh)
            else:
                ends = [(-bw / 2, -bh / 2), (bw / 2, -bh / 2), (bw / 2, bh / 2), (-bw / 2, bh / 2)]
                self.corners([(x + a, y + b) for a, b in (o.turn(*p, angle) for p in ends)])

        if r <= NEAR:
            return bar(width, height)
        if abs(w - r) < NEAR and abs(h - r) < NEAR:
            return self.disc(x, y, r)
        bar(width - 2 * r, height)
        if h - r > NEAR:
            bar(width, height - 2 * r)
        spots = {(sx * (w - r), sy * (h - r)) for sx in (-1, 1) for sy in (-1, 1)}
        for spot in sorted({(round(a, 9) + 0.0, round(b, 9) + 0.0) for a, b in spots}):
            dx, dy = spot if square else o.turn(*spot, angle)
            self.disc(x + dx, y + dy, r)


def _draw(pad: Pad, z: str) -> _Pieces:
    pieces = _Pieces(z)
    if not pad.polygons:
        pieces.box(pad.x, pad.y, pad.width, pad.height, pad.corner, pad.rotation % 180)
        return pieces
    for loop in solid(merged(pad_regions(pad))):
        if o.area(loop) < 1e-9:
            continue
        try:
            for piece in triangles(loop):
                pieces.corners(piece)
        except ValueError:
            raise ConvertError(
                f"the outline of pad {pad.number} is too tangled for pcb.py"
            ) from None
    return pieces


def write(part: Component) -> tuple[str, list[str]]:
    shape = part.shape
    rows: list[str] = []
    numbers, first, holes, apertures, convex, count = [""], True, [], 0, False, 0
    for pad in shape.pads:
        land = land_of(pad)
        if land.hole:
            h = land.hole
            z = "zb,zt"
            cut = _Pieces(z)
            cut.box(h.x, h.y, h.width, h.height, min(h.width, h.height) / 2, h.angle)
            convex |= cut.convex
            holes.append((pad, cut.rows))
        if not land.sides:
            apertures += not land.hole
            continue
        if not land.sides <= {"F", "B"}:
            raise ConvertError(f"pad {pad.number}: pcb.py has a top and a bottom only")
        if pad.drill and bare(pad) and not pad.polygons:
            continue
        z = "zb,zt" if land.sides == {"F", "B"} else "zt,zt" if "F" in land.sides else "zb,zb"
        drawn = _draw(pad, z)
        convex |= drawn.convex
        count += len(drawn.rows)
        if count > MAX_PIECES:
            raise ConvertError("the part needs too many pieces for pcb.py")
        name = shape.pin_names.get(pad.number, "")
        rows += [
            "#",
            f"# pin {plain(pad.number, 20) or '-'}{': ' + plain(name, 60) if name else ''}",
            "#",
        ]
        for piece in drawn.rows:
            rows.append(
                f"self.shape = {piece}" if first else f"self.shape = add(self.shape,{piece})"
            )
            first = False
        rows.append(f"self.pad.append(point({_n(pad.x)},{_n(-pad.y)},{z.split(',')[1]}))")
        numbers.append(pad.number)
        if text := plain(name or pad.number, 20):
            at = "self.pad[-1].x,self.pad[-1].y,self.pad[-1].z"
            rows.append(f"self.labels.append(self.text({at},{text!r}))")
    if first:
        rows.append("self.shape = false")
    drills = [(p, r) for p, found in holes for r in found]
    for i, (_, piece) in enumerate(drills):
        rows.append(f"self.holes = {piece}" if not i else f"self.holes = add(self.holes,{piece})")
    lost = [f"{apertures} mask or paste pads without copper"] if apertures else []
    if any(p.plated for p, _ in holes) and any(not p.plated for p, _ in holes):
        lost.append("which holes are plated")
    if shape.courtyard:
        lost.append("the courtyard")
    if part.marks:
        lost.append("silkscreen lines")
    about = [f"# {plain(t, 100)}" for t in (part.description or part.name,) if plain(t)]
    head = ["#", *about, "#"]
    body = [
        "self.value = value", "self.labels = []", "self.pad = [point(0,0,0)]", *rows,
        f"self.numbers = {numbers!r}",
    ]  # fmt: skip
    if drills:
        body.append(f"self.plated = {[p.plated for p, _ in holes]!r}")
        body.append(f"self.drilled = {[p.number for p, _ in holes]!r}")
        body.append(f"self.drill_pieces = {[len(r) for _, r in holes]!r}")
    text = f"{_CONVEX}\n" if convex else ""
    text += f"class {identifier(part.name)}(part):\n"
    text += "".join(f"   {line}\n" for line in head)
    text += "   def __init__(self,value='',zb=-0.06,zt=0):\n"
    text += "".join(f"      {line}\n" for line in body)
    return text, lost


__all__ = ["write"]
