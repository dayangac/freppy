from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from bench.placement import strip
from freppy.export import write_kicad_pcb
from freppy.models import Board, Design, Net, Node, Part, Pin, Placement
from freppy.parts import load_part

SMALL = [
    "Resistor_SMD:R_0402_1005Metric", "Resistor_SMD:R_0603_1608Metric",
    "Capacitor_SMD:C_0603_1608Metric", "Capacitor_SMD:C_0805_2012Metric",
    "LED_SMD:LED_0603_1608Metric", "Diode_SMD:D_SOD-123", "Package_TO_SOT_SMD:SOT-23",
]  # fmt: skip
LARGE = [
    "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Package_SO:TSSOP-16_4.4x5mm_P0.65mm",
    "Package_QFP:LQFP-48_7x7mm_P0.5mm", "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
    "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", "Package_TO_SOT_SMD:TO-252-2",
]  # fmt: skip
ROUND = [
    "Capacitor_THT:CP_Radial_D6.3mm_P2.50mm", "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm",
    "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm", "Buzzer_Beeper:Buzzer_12x9.5RM7.6",
]  # fmt: skip
HEADERS = [
    "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
    "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical",
]
OUTLINES = {
    "rect": [(0, 0), (1.3, 0), (1.3, 1), (0, 1)],
    "ell": [(0, 0), (1.3, 0), (1.3, 0.55), (0.6, 0.55), (0.6, 1.2), (0, 1.2)],
    "round": [(math.cos(a), math.sin(a)) for a in np.linspace(0, math.tau, 48, endpoint=False)],
    "notch": [(0, 0), (0.5, 0), (0.5, 0.3), (0.8, 0.3), (0.8, 0), (1.3, 0), (1.3, 1), (0, 1)],
}  # fmt: skip


def _area(loop) -> float:
    x, y = np.array(loop, dtype=float).T
    return abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))) / 2


def dev_design(name: str, seed: int, count: int, outline: str, round_share: float) -> Design:
    rng = np.random.default_rng(seed)
    kinds = [HEADERS[rng.integers(2)] for _ in range(1 + count // 30)]
    while len(kinds) < count:
        r = rng.random()
        pool = ROUND if r < round_share else LARGE if r < round_share + 0.2 else SMALL
        kinds.append(pool[rng.integers(len(pool))])
    shapes = [load_part(k) for k in kinds]
    loop = np.array(OUTLINES[outline], dtype=float)
    scale = math.sqrt(sum(_area(s.courtyard) for s in shapes) / 0.4 / _area(loop))
    loop = (loop - loop.min(axis=0)) * scale + 20
    high = loop.max(axis=0)
    parts, pads, ends = [], [], []
    for n, (kind, shape) in enumerate(zip(kinds, shapes, strict=True)):
        header = "PinHeader" in kind
        ref = f"{'J' if header else 'U'}{n}"
        if header:
            x, y = 20 + 0.35 * scale + 6 * n, high[1] - 18
            x, y = float(20 + 3 + 4 * n), float((loop[:, 1].min() + high[1]) / 2 - 6)
            if outline == "round":
                x += 0.15 * scale
        else:
            x, y = (float(v) for v in rng.uniform(loop.min(axis=0), high))
        place = Placement(x=round(x, 2), y=round(y, 2))
        numbers = dict.fromkeys(p.number for p in shape.pads if p.number)
        ends += [(ref, p) for p in numbers]
        parts.append(
            Part(ref=ref, footprint=kind, placement=place, pins=[Pin(number=p) for p in numbers])
        )
        pads += [
            p.model_copy(update={"ref": ref, "x": p.x + place.x, "y": p.y + place.y})
            for p in shape.pads
        ]
    order = rng.permutation(len(ends))
    nets, at = [], 0
    while at + 1 < len(ends):
        size = int(rng.choice([2, 2, 2, 3, 4, 8]))
        group = [ends[k] for k in order[at : at + size]]
        nets.append(Net(name=f"N{len(nets)}", nodes=[Node(ref=r, pin=p) for r, p in group]))
        at += size
    board = Board(outline=[loop.tolist()], layers=["F.Cu", "B.Cu"], pads=pads)
    return Design(name=name, format="kicad", source="", parts=parts, nets=nets, board=board)


def write_dev_boards(folder: Path, count: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    sizes = [10, 20, 35, 50, 75, 100]
    for n in range(count):
        plain = n % 2 == 0
        shape = "rect" if plain else ["ell", "round", "notch"][n // 2 % 3]
        name = f"dev{n:02d}_{sizes[n % len(sizes)]}_{shape}"
        design = dev_design(name, 100 + n, sizes[n % len(sizes)], shape, 0.03 if plain else 0.3)
        path = folder / f"{name}.kicad_pcb"
        write_kicad_pcb(design, path)
        path.write_text(strip(path.read_text()))
        rows.append({"name": name, "path": f"{name}.kicad_pcb", "awkward": not plain})
    (folder / "boards.json").write_text(json.dumps(rows, indent=1))
