from __future__ import annotations

import math
import random

from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Placement

F, B = "F.Cu", "B.Cu"


def smd(points, w, h):
    return [(str(i + 1), x, y, w, h, None) for i, (x, y) in enumerate(points)]


def two_pin():
    return smd([(-0.95, 0), (0.95, 0)], 1.0, 1.3), (3.4, 1.9)


def soic(pins=8):
    side = pins // 2
    y0 = -(side - 1) * 0.635
    left = [(-2.7, y0 + i * 1.27) for i in range(side)]
    right = [(2.7, y0 + (side - 1 - i) * 1.27) for i in range(side)]
    return smd(left + right, 1.5, 0.6), (7.4, side * 1.27 + 0.6)


def tqfp32():
    a = [(-4.2, -2.8 + 0.8 * i) for i in range(8)]
    pads = [(str(i + 1), x, y, 1.5, 0.5, None) for i, (x, y) in enumerate(a)]
    for turn in range(1, 4):
        for i in range(8):
            x, y = a[i]
            for _ in range(turn):
                x, y = y, -x
            w, h = (1.5, 0.5) if turn % 2 == 0 else (0.5, 1.5)
            pads.append((str(turn * 8 + i + 1), x, y, w, h, None))
    return pads, (10.6, 10.6)


def header(pins):
    y0 = -(pins - 1) * 1.27
    pads = [(str(i + 1), 0, y0 + 2.54 * i, 1.7, 1.7, 1.0) for i in range(pins)]
    return pads, (2.6, pins * 2.54)


def make(placed, nets, size, name="board", layers=(F, B)) -> Design:
    """`placed`: ref -> (pads, x, y, angle); `nets`: name -> ["R1.1", ...]."""
    of = {node: net for net, nodes in nets.items() for node in nodes}
    pads, parts = [], []
    for ref, (shape, x, y, *turn) in placed.items():
        angle = turn[0] if turn else 0
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        for number, px, py, w, h, drill in shape:
            pads.append(
                Pad(ref=ref, number=number, net=of.get(f"{ref}.{number}"),
                    x=round(x + px * cos + py * sin, 6), y=round(y + py * cos - px * sin, 6),
                    width=w, height=h, rotation=angle, shape="circle" if drill else "rect",
                    layers=["*.Cu"] if drill else [F], drill=drill)
            )  # fmt: skip
        parts.append(
            Part(ref=ref, placement=Placement(x=x, y=y, rotation=angle),
                 pins=[Pin(number=p[0], net=of.get(f"{ref}.{p[0]}")) for p in shape])
        )  # fmt: skip
    w, h = size
    return Design(
        name=name,
        format="kicad",
        source="generated",
        parts=parts,
        nets=[
            Net(name=n, nodes=[Node(ref=r, pin=p) for r, p in (x.split(".") for x in nodes)])
            for n, nodes in nets.items()
        ],
        board=Board(outline=[[(0, 0), (w, 0), (w, h), (0, h)]], layers=list(layers), pads=pads),
    )


def generated(count: int, seed: int = 0, spread: float = 1.0, wires: float = 2.0) -> Design:
    """A plausible placed board: chips with nearby passives, a header, shared GND and VCC."""
    rng = random.Random(f"{count}/{seed}")
    kinds = []
    for i in range(count):
        if i == 0 and count >= 4:
            kinds.append(("J", header(min(8, 3 + count // 5))))
        elif i % 8 == 1 and count >= 20 and i < 10:
            kinds.append(("U", tqfp32()))
        elif i % 6 == 1 and count >= 4:
            kinds.append(("U", soic(rng.choice([8, 14]))))
        else:
            kinds.append((rng.choice("RC"), (two_pin()[0], (3.4, 3.4))))
    gap = 1.6 * spread
    area = sum((b[0] + gap) * (b[1] + gap) for _, (_, b) in kinds)
    width = max((area * 1.5) ** 0.5, max(b[0] for _, (_, b) in kinds) + 4)
    placed, x, y, row = {}, 2.0, 2.0, 0.0
    order = sorted(range(count), key=lambda i: -kinds[i][1][1][1])
    centre = {}
    for i in order:
        prefix, (pads, (w, h)) = kinds[i]
        if x + w + 2 > width and x > 2:
            x, y, row = 2.0, y + row + gap, 0.0
        ref = f"{prefix}{i + 1}"
        cx, cy = x + w / 2 + rng.uniform(-0.2, 0.2), y + h / 2 + rng.uniform(-0.2, 0.2)
        angle = rng.choice([0, 0, 90, 90, 45, 30]) if len(pads) == 2 else 0
        placed[ref] = (pads, round(cx, 3), round(cy, 3), angle)
        centre[ref] = (cx, cy)
        x, row = x + w + gap, max(row, h)
    size = (round(width + 1, 2), round(y + row + 2, 2))

    nets: dict[str, list[str]] = {"GND": [], "VCC": []}
    free: list[tuple[str, str]] = []
    for ref, (pads, *_) in placed.items():
        for k, pad in enumerate(pads):
            many = len(pads) > 2
            if many and k % 16 == 0 or not many and k == 1 and ref[0] == "C":
                nets["GND"].append(f"{ref}.{pad[0]}")
            elif many and k % 16 == 1 or not many and k == 0 and ref[0] == "C":
                nets["VCC"].append(f"{ref}.{pad[0]}")
            else:
                free.append((ref, pad[0]))
    rng.shuffle(free)
    keep = free[: max(2, min(len(free), int(count * wires)))]
    k = 0
    while len(keep) > 1:
        ref, pin = keep.pop()
        near = sorted(
            keep,
            key=lambda o: (o[0] == ref, abs(centre[o[0]][0] - centre[ref][0])
                           + abs(centre[o[0]][1] - centre[ref][1])),
        )[: rng.choice([1, 1, 2])]  # fmt: skip
        k += 1
        nets[f"N{k}"] = [f"{ref}.{pin}", *(f"{r}.{p}" for r, p in near)]
        for item in near:
            keep.remove(item)
    return make(placed, {n: v for n, v in nets.items() if len(v) > 1}, size, f"gen{count}")
