from __future__ import annotations

from freppy.author.plan import Plan, PlanPart
from freppy.author.symbols import load_symbol
from freppy.author.toolkit import place_pads
from freppy.features.edit.context import Context
from freppy.features.edit.ops import Route
from freppy.features.edit.session import Session
from freppy.machine import get_machine
from freppy.models import Board, Design, Net, Node, Part, Pin, Placement
from freppy.parts import load_part

R6, R8 = "Resistor_SMD:R_0603_1608Metric", "Resistor_SMD:R_0805_2012Metric"
C6, C8 = "Capacitor_SMD:C_0603_1608Metric", "Capacitor_SMD:C_0805_2012Metric"
SOT23, SOT223 = "Package_TO_SOT_SMD:SOT-23", "Package_TO_SOT_SMD:SOT-223-3_TabPin2"
LED8 = "LED_SMD:LED_0805_2012Metric"


def part(ref, value, symbol, footprint, nets, at=(10, 10), **more) -> Part:
    """`nets` in the order of the pin numbers."""
    pins = sorted(load_symbol(symbol).pins, key=lambda p: (len(p.number), p.number))
    made = [
        Pin(number=p.number, name=p.name, etype=p.etype, net=net)
        for p, net in zip(pins, nets, strict=True)
    ]
    return Part(
        ref=ref, value=value, lib_id=symbol, footprint=footprint, pins=made,
        placement=Placement(x=at[0], y=at[1]), **more,
    )  # fmt: skip


def design(*parts: Part, size=(50, 40)) -> Design:
    nets: dict[str, list[Node]] = {}
    pads = []
    for p in parts:
        for pin in p.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=p.ref, pin=pin.number))
        owner = {(p.ref, x.number): x.net for x in p.pins if x.net}
        shape = PlanPart(ref=p.ref, value=p.value, source=p.footprint, shape=load_part(p.footprint))
        pads += place_pads(shape, p.placement, owner)
    w, h = size
    board = Board(layers=["F.Cu", "B.Cu"], outline=[[(0, 0), (w, 0), (w, h), (0, h)]], pads=pads)
    return Design(
        name="demo", format="kicad", source="demo.kicad_pcb", parts=list(parts), board=board,
        nets=[Net(name=n, nodes=x) for n, x in nets.items()],
    )  # fmt: skip


def supply(**more) -> Design:
    """5 V in, a regulator to 3.3 V, capacitors, a lamp, and a relay coil on a transistor."""
    return design(
        part("J1", "5V", "Connector_Generic:Conn_01x02",
             "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", ["+5V", "GND"], (5, 8)),
        part("U1", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3", SOT223, ["GND", "+3V3", "+5V"], (17, 10)),
        part("C1", more.get("c1", "10uF"), "Device:C", C8, ["+5V", "GND"], (10, 20)),
        part("C2", more.get("c2", "100nF"), "Device:C", C8, ["+3V3", "GND"], (26, 10)),
        part("R1", more.get("r1", "1k"), "Device:R", R8, ["+3V3", "LAMP"], (32, 10)),
        part("D1", more.get("d1", "Green"), "Device:LED", LED8, ["GND", "LAMP"], (32, 16)),
        part("Q1", more.get("q1", "2N7002"), "Transistor_FET:2N7002", SOT23, ["DRIVE", "GND", "COIL"], (22, 26)),
        part("R2", "10k", "Device:R", R8, ["DRIVE", "GND"], (16, 26)),
        part("D2", "1N4148W", "Diode:1N4148W", "Diode_SMD:D_SOD-123", ["+5V", "COIL"], (28, 24)),
        part("J2", "Coil", "Connector_Generic:Conn_01x03",
             "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical", ["+5V", "COIL", "DRIVE"], (38, 24)),
    )  # fmt: skip


def routed(made: Design) -> Design:
    session = Session(made, Context(get_machine("jlcpcb-2layer"), "design"))
    session.do(Route())
    assert session.verdict.finished, [f.title for f in session.verdict.errors]
    return session.state().design


def plan_for(board: Design) -> Plan:
    parts = []
    for p in board.parts:
        names = {x.number: x.name for x in p.pins}
        shape = load_part(p.footprint).model_copy(update={"pin_names": names})
        types = {x.number: x.etype for x in p.pins}
        parts.append(
            PlanPart(ref=p.ref, value=p.value, source=p.footprint, symbol=p.lib_id or "", pin_types=types, shape=shape)
        )  # fmt: skip
    nets = {n.name: [(x.ref, x.pin) for x in n.nodes] for n in board.nets}
    return Plan(title="demo", parts=parts, nets=nets)
