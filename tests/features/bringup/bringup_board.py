from freppy.models import Board, Cite, Design, Limit, Net, Node, Pad, Part, PartFacts, Pin, PinFact


def part(ref, value, pins, lib="", **more):
    """`pins` maps a number to (name, net) or (name, net, type)."""
    made = [
        Pin(number=n, name=p[0], net=p[1], etype=p[2] if len(p) > 2 else "passive")
        for n, p in pins.items()
    ]
    return Part(ref=ref, value=value, lib_id=lib, pins=made, **more)


def two(ref, value, a, b, **more):
    return part(ref, value, {"1": ("~", a), "2": ("~", b)}, **more)


def design(*parts, board=True, name="demo"):
    """Every pin gets a pad, in one row for each part."""
    pads, nets = [], {}
    for row, p in enumerate(parts):
        for column, pin in enumerate(p.pins):
            pads.append(
                Pad(
                    ref=p.ref, number=pin.number, net=pin.net, x=5 + 2.54 * column, y=5 + 4 * row,
                    width=1.7, height=1.7, layers=["*.Cu"], drill=1.0,
                )
            )  # fmt: skip
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=p.ref, pin=pin.number))
    edge = [[(0, 0), (60, 0), (60, 80), (0, 80)]]
    return Design(
        name=name, format="kicad", source="demo.kicad_sch", parts=list(parts),
        nets=[Net(name=n, nodes=x) for n, x in nets.items()],
        board=Board(outline=edge, layers=["F.Cu", "B.Cu"], pads=pads) if board else None,
    )  # fmt: skip


def chip(ref="U1", value="STM32G030K6T6", **nets):
    """A small controller. Keyword names are port names, values are nets."""
    pins = {"1": ("VDD", "+3V3", "power_in"), "2": ("GND", "GND", "power_in")}
    for i, (name, net) in enumerate(nets.items()):
        pins[str(i + 3)] = (name.replace("__", "/"), net, "bidirectional")
    for i in range(4):
        pins[str(len(nets) + 3 + i)] = (f"PC{i}", None, "bidirectional")
    return part(ref, value, pins, "MCU_ST_STM32G0:STM32G030K6Tx")


REGULATOR = {
    "1": ("GND", "GND", "power_in"),
    "2": ("VO", "+3V3", "power_out"),
    "3": ("VI", "+5V", "power_in"),
}


def usual(**more):
    """5 V connector, regulator, controller, LED, button, I2C, serial and SWD."""
    return design(
        part("J1", "5V IN", {"1": ("Pin_1", "+5V"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02"),
        part("U2", "AMS1117-3.3", REGULATOR, "Regulator_Linear:AMS1117-3.3"),
        chip(PB6="SCL", PB7="SDA", PA5="LED", PA0="BTN", PA2="TX", PA3="RX", PA13="SWDIO", PA14="SWCLK"),
        two("R1", "4k7", "SCL", "+3V3"),
        two("R2", "4k7", "SDA", "+3V3"),
        two("R3", "1k", "LED", "Net-(D1-A)"),
        part("D1", "LED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"),
        two("SW1", "BTN", "BTN", "GND"),
        part("J2", "I2C", {"1": ("Pin_1", "GND"), "2": ("Pin_2", "+3V3"), "3": ("Pin_3", "SDA"), "4": ("Pin_4", "SCL")}, "Connector:Conn_01x04"),
        part("J3", "SWD", {"1": ("Pin_1", "+3V3"), "2": ("Pin_2", "SWDIO"), "3": ("Pin_3", "SWCLK"), "4": ("Pin_4", "GND")}, "Connector:Conn_01x04"),
        part("J4", "UART", {"1": ("Pin_1", "GND"), "2": ("Pin_2", "TX"), "3": ("Pin_3", "RX")}, "Connector:Conn_01x03"),
        **more,
    )  # fmt: skip


def facts(ref="U1", pins=(), limits=(), mpn="STM32G030K6T6"):
    return {ref: PartFacts(mpn=mpn, source="ds.pdf", pins=list(pins), limits=list(limits))}


def strap(number, name, function, page=9):
    return PinFact(
        number=number, name=name, function=function, cite=Cite(source="ds.pdf", page=page)
    )


def limit(parameter, low, high, pin=None, page=7):
    return Limit(
        parameter=parameter,
        pin=pin,
        min=low,
        max=high,
        unit="V",
        kind="recommended",
        cite=Cite(source="ds.pdf", page=page),
    )
