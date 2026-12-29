from __future__ import annotations

from freppy.author.pour import pour
from freppy.features.edit.clean import plan_for
from freppy.features.edit.context import Context
from freppy.features.edit.ops import Route
from freppy.features.edit.session import Session
from freppy.machine import get_machine
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Placement, Track


def resistor(ref: str, x: float, y: float, nets: tuple[str, str]) -> tuple[Part, list[Pad]]:
    part = Part(
        ref=ref, value="1k", footprint="Resistor_SMD:R_0805_2012Metric",
        placement=Placement(x=x, y=y),
    )  # fmt: skip
    pads = [
        Pad(ref=ref, number=n, net=net, x=x + dx, y=y, width=1, height=1.4, shape="rect",
            layers=["F.Cu", "F.Mask", "F.Paste"], drill_offset=(0.0, 0.0))
        for n, dx, net in (("1", -0.95, nets[0]), ("2", 0.95, nets[1]))
    ]  # fmt: skip
    return part, pads


def small_board() -> Design:
    """Four resistors in a ring, without tracks."""
    made = [
        resistor("R1", 8, 6, ("A", "B")), resistor("R2", 20, 6, ("B", "C")),
        resistor("R3", 20, 16, ("D", "C")), resistor("R4", 8, 16, ("A", "D")),
    ]  # fmt: skip
    pads = [p for _, own in made for p in own]
    nets = [
        Net(name=n, nodes=[Node(ref=p.ref, pin=p.number) for p in pads if p.net == n]) for n in "ABCD"
    ]
    board = Board(
        layers=["F.Cu", "B.Cu"], outline=[[(0, 0), (28, 0), (28, 22), (0, 22)]], pads=pads
    )
    return Design(name="small", format="kicad", source="small.kicad_pcb", parts=[p for p, _ in made], nets=nets, board=board)


def small_session(folder=None) -> Session:
    return Session(small_board(), Context(get_machine("jlcpcb-2layer"), "build"), folder)


def one_sided(folder=None) -> Session:
    """The ring on a board with copper on the front only, where a wire link joins net B."""
    s = Session(small_board(), Context(get_machine("mill-1-64"), "build"), folder)
    s.do(Route())
    design = s.state().design.model_copy(deep=True)
    board = design.board
    board.tracks = [t for t in board.tracks if t.net != "B"]
    ends = [(8.95, 3.5), (19.05, 3.5)]
    for (x, y), n in zip(ends, "12", strict=True):
        board.pads.append(Pad(ref="W1", number=n, net="B", x=x, y=y, width=1.8, height=1.8,
                              shape="circle", layers=["F.Cu"], drill=0.8))  # fmt: skip
        board.tracks.append(Track(x1=x, y1=y, x2=x, y2=6, width=0.4, layer="F.Cu", net="B"))
    design.parts.append(Part(
        ref="W1", value="wire link", pins=[Pin(number=n, net="B") for n in "12"],
        joined=[["1", "2"]], placement=Placement(x=14, y=3.5),
    ))  # fmt: skip
    next(n for n in design.nets if n.name == "B").nodes += [Node(ref="W1", pin=n) for n in "12"]
    return Session(design, s.ctx, folder)


def poured_session(folder=None) -> Session:
    """The same board with net A as ground, its tracks laid and copper areas on both sides."""
    design = small_board()
    board = design.board
    board.pads = [p.model_copy(update={"net": "GND"}) if p.net == "A" else p for p in board.pads]
    design.nets[0].name = "GND"
    ctx = Context(get_machine("jlcpcb-2layer"), "build")
    first = Session(design, ctx)
    first.do(Route())
    laid, _ = pour(plan_for(first.state(), ctx), first.state().design, ctx.machine)
    return Session(laid, ctx, folder)
