from __future__ import annotations

import json
from dataclasses import dataclass, field

from freppy.author.plan import Plan, PlanPart
from freppy.author.saved import SavedPlan, read_plan
from freppy.author.schemas import Idea, Rule
from freppy.author.toolkit import Toolkit
from freppy.features.why.builds import Bench, attempt
from freppy.machine import get_machine
from freppy.models import Build, BuildConfig, Outline, Zone
from freppy.parts import load_part

R = "Resistor_SMD:R_0805_2012Metric"
SO14 = "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"
HOLE = "MountingHole:MountingHole_3.2mm_M3"
RING = "MountingHole:MountingHole_3.2mm_M3_Pad"


def header(pins: int, turn: str = "Vertical") -> str:
    return f"Connector_PinHeader_2.54mm:PinHeader_1x{pins:02d}_P2.54mm_{turn}"


def neck(high: float) -> list[tuple[float, float]]:
    """Two rooms of 30 x 10 mm in all, joined by a neck of this height."""
    top, low = 5 - high / 2, 5 + high / 2
    return [(0, 0), (12, 0), (12, top), (18, top), (18, 0), (30, 0),
            (30, 10), (18, 10), (18, low), (12, low), (12, 10), (0, 10)]  # fmt: skip


@dataclass
class Bad:
    """A board that cannot be laid out, with the reason known before anyone looks."""

    name: str
    machine: str
    size: tuple[float, float]
    parts: dict[str, str]
    nets: dict[str, str]
    # Middle of the body of parts that the user holds in place.
    held: dict[str, tuple[float, float]]
    # Any of these kinds is the true cause; `names` must turn up in the answer.
    truth: tuple[str, ...]
    names: tuple[str, ...] = ()
    layers: int | None = None
    currents: dict[str, float] = field(default_factory=dict)
    points: list[tuple[float, float]] = field(default_factory=list)
    # The change that takes the cause away. The same board must then be laid out.
    cure: dict = field(default_factory=dict)

    def plan(self) -> dict:
        width, height = self.size
        parts = [
            PlanPart(ref=ref, value=ref, source=source, shape=load_part(source))
            for ref, source in self.parts.items()
        ]
        nets = {n: [tuple(p.split(".")) for p in pins.split()] for n, pins in self.nets.items()}
        used = {p for pins in nets.values() for p in pins}
        loose = [(p.ref, n) for p in parts for n in p.numbers if (p.ref, n) not in used]
        outline = (
            Outline(shape="polygon", points=self.points)
            if self.points
            else Outline(shape="rect", width=width, height=height, corner=0)
        )
        plan = Plan(
            title=self.name, parts=parts, nets=nets, no_connect=loose, width=width, height=height,
            size_fixed=True, outline=outline, currents=self.currents, volts=dict.fromkeys(self.currents, 12),
        )  # fmt: skip
        rules = [Rule(kind="fixed", items=[r], x=x, y=y, must=True) for r, (x, y) in self.held.items()]
        idea = Idea(name="plain", rationale="", rules=rules)
        saved = SavedPlan(plan=plan, ideas=[idea], findings=[], outline=outline, layers=self.layers or (1 if self.machine == MILL else 2))
        return saved.model_dump(mode="json")

    def store(self, engine, build_id: str) -> str:
        """The circuit as an ended build, so that the engine lays it out again by itself."""
        folder = engine.builds.dir / build_id
        folder.mkdir(parents=True)
        config = BuildConfig(machine=self.machine, layers=self.layers)
        build = Build(id=build_id, spec=self.name, config=config, status="failed", created=1)
        (folder / "run.json").write_text(build.model_dump_json())
        (folder / "plan.json").write_text(json.dumps(self.plan()))
        return build_id


FAB, MILL = "jlcpcb-2layer", "mill-1-64"
ROW = {f"N{i}": f"J1.{i} J2.{i}" for i in range(1, 5)}
RESISTORS = {f"R{i}": R for i in range(1, 11)}
TEN = {f"N{i}": f"U1.{i} R{i}.1" for i in range(1, 11)} | {
    "GND": " ".join(f"R{i}.2" for i in range(1, 11)) + " J1.1"
}

BOARDS = [
    Bad("too small, fab", FAB, (13, 11), {"U1": SO14, "J1": header(2), **RESISTORS}, TEN, {},
        ("room",), cure={"size": (30, 26)}),
    Bad("too small, mill", MILL, (20, 16), {"U1": SO14, "J1": header(2), **RESISTORS}, TEN, {},
        ("room", "several", "crossing", "part", "track"), cure={"size": (50, 46)}),
    Bad("connector longer than the board", FAB, (22, 20), {"J1": header(10), "R1": R, "R2": R},
        {"A": "J1.1 R1.1", "B": "R1.2 R2.1", "C": "R2.2 J1.10"}, {}, ("room",), ("J1",),
        cure={"size": (30, 20)}),
    Bad("two nets that cross, mill", MILL, (8.44, 11.6), {"J1": header(4), "J2": header(4)},
        {"N1": "J1.1 J2.2", "N2": "J1.2 J2.1", "N3": "J1.3 J2.3", "N4": "J1.4 J2.4"},
        {"J1": (2.3, 5.8), "J2": (6.14, 5.8)}, ("crossing",), cure={"nets": ROW}),
    Bad("mounting hole in the way, fab", FAB, (30, 7.2), {"J1": header(1), "J2": header(1), "H1": RING},
        {"A": "J1.1 J2.1"}, {"J1": (3, 3.6), "J2": (27, 3.6), "H1": (15, 3.6)},
        ("hole",), ("H1",), cure={"size": (30, 12)}),
    Bad("mounting hole in the way, mill", MILL, (15.64, 7.8), {"J1": header(1), "J2": header(1), "H1": RING},
        {"A": "J1.1 J2.1"}, {"J1": (2.3, 3.9), "J2": (13.34, 3.9), "H1": (7.82, 3.9)},
        ("hole",), ("H1",), cure={"size": (15.64, 12)}),
    Bad("connector in the way, mill", MILL, (12.28, 11.6), {"J1": header(4), "J2": header(4), "J3": header(4)},
        {"A": "J1.2 J2.2"}, {"J1": (2.3, 5.8), "J2": (9.98, 5.8), "J3": (6.14, 5.8)},
        ("part",), ("J3",), cure={"size": (12.28, 18)}),
    Bad("wide track, fab", FAB, (40, 7.5), {"J1": header(1), "J2": header(1), "H1": HOLE},
        {"A": "J1.1 J2.1"}, {"J1": (4, 3.75), "J2": (36, 3.75), "H1": (20, 3.75)},
        ("width",), ("H1",), currents={"A": 8}, cure={"currents": {"A": 0.5}}),
    Bad("wide track, mill", MILL, (15.64, 8.2), {"J1": header(1), "J2": header(1), "H1": HOLE},
        {"A": "J1.1 J2.1"}, {"J1": (2.3, 4.1), "J2": (13.34, 4.1), "H1": (7.82, 4.1)},
        ("width",), ("H1",), currents={"A": 5}, cure={"currents": {"A": 0.5}}),
    Bad("pins closer than the tool, mill", MILL, (30, 24),
        {"U1": "Package_SO:TSSOP-14_4.4x5mm_P0.65mm", "R1": R}, {"A": "U1.2 R1.1", "B": "U1.9 R1.2"}, {},
        ("rule",), ("U1",), cure={"parts": {"U1": SO14, "R1": R}}),
    Bad("power tab in the way on one layer, fab", FAB, (25.4, 11.5),
        {"J1": header(4), "J2": header(4), "U1": "Package_TO_SOT_SMD:TO-263-2"}, {"A": "J1.2 J2.2"},
        {"J1": (2.3, 5.75), "J2": (23.09, 5.75), "U1": (12.695, 5.75)}, ("part",), ("U1",), layers=1,
        cure={"layers": 2}),
    Bad("narrow neck in the board, fab", FAB, (30, 10), {"J1": header(1), "J2": header(1)},
        {"A": "J1.1 J2.1"}, {"J1": (4, 5), "J2": (26, 5)}, ("edge",), points=neck(0.5),
        cure={"points": neck(3)}),
    Bad("one part too many, fab", FAB, (17.5, 10.4), {"J1": header(6), "J2": header(6), "J3": header(6)},
        {f"N{i}": f"J1.{i} J2.{i} J3.{i}" for i in range(1, 7)}, {}, ("room",), cure={"size": (17.5, 14)}),
]  # fmt: skip

# Made after the search was written, and run once.
FRESH = [
    Bad("long connector on a small board, mill", MILL, (14, 14), {"J1": header(6), "R1": R},
        {"A": "J1.1 R1.1", "B": "R1.2 J1.6"}, {}, ("room",), ("J1",), cure={"size": (30, 26)}),
    Bad("wide track through a neck, fab", FAB, (30, 10), {"J1": header(1), "J2": header(1)},
        {"A": "J1.1 J2.1"}, {"J1": (4, 5), "J2": (26, 5)}, ("width",), points=neck(2),
        currents={"A": 7}, cure={"points": neck(6)}),
    Bad("hole on one layer, fab", FAB, (15.64, 7.2), {"J1": header(1), "J2": header(1), "H1": RING},
        {"A": "J1.1 J2.1"}, {"J1": (2.3, 3.6), "J2": (13.34, 3.6), "H1": (7.82, 3.6)}, ("hole",),
        ("H1",), layers=1, cure={"size": (15.64, 12)}),
    Bad("three rows that cross, mill", MILL, (8.44, 9.06), {"J1": header(3), "J2": header(3)},
        {"N1": "J1.1 J2.1", "N2": "J1.2 J2.3", "N3": "J1.3 J2.2"},
        {"J1": (2.3, 4.53), "J2": (6.14, 4.53)}, ("crossing",),
        cure={"nets": {f"N{i}": f"J1.{i} J2.{i}" for i in range(1, 4)}}),
]  # fmt: skip


def own_board(engine, name: str) -> str:
    """A board file of a user with one open connection. Returns its path in the workspace."""
    bad = OWN[name]
    machine = get_machine(bad.machine)
    saved = read_plan(bad.plan(), machine)
    bench = Bench(saved, "plain", None, machine, None, [], placed=False)
    design = attempt(bench.anew("arrange", 0), Toolkit()).candidate.design
    board = design.board
    board.tracks, board.vias = [], []
    board.pads = [p for p in board.pads if not p.ref.startswith("W")]
    design.parts = [p for p in design.parts if p.value != "wire link"]
    for net in design.nets:
        net.nodes = [n for n in net.nodes if not n.ref.startswith("W")]
    if name == "keep-out area":
        square = [(12, 0.0), (18, 0.0), (18, 10), (12, 10)]
        board.zones = [Zone(net=None, layers=["F.Cu", "B.Cu"], polygon=square, keepout=True)]
    path = engine.root / f"{name.replace(' ', '-')}.kicad_pcb"
    engine.modules.write_kicad_pcb(design, path, machine)
    return path.name


OWN = {
    "keep-out area": Bad(
        "keep-out area", FAB, (30, 10), {"J1": header(1), "J2": header(1)}, {"A": "J1.1 J2.1"},
        {"J1": (4, 5), "J2": (26, 5)}, ("area",),
    ),
    "part to turn": Bad(
        "part to turn", MILL, (34, 11.6), {"J1": header(4), "J2": header(4), "U1": header(4)},
        {"A": "J1.2 J2.2", "B": "J2.4 U1.4"}, {"J1": (2.3, 5.8), "J2": (31.7, 5.8), "U1": (17, 5.8)},
        ("part",), ("U1",),
    ),
}  # fmt: skip
