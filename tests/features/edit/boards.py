from __future__ import annotations

from freppy.author.pour import pour
from freppy.features.edit.clean import plan_for
from freppy.features.edit.context import Context
from freppy.features.edit.ops import Route
from freppy.features.edit.session import Session
from freppy.machine import get_machine
from freppy.models import Board, Design, Net, Node, Pad, Part, Placement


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
