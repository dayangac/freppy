import math

from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Placement

SIGNALS = {
    "PB6": "SCL", "PB7": "SDA", "PA2": "TX", "PA3": "RX", "PA13": "SWDIO", "PA14": "SWCLK", "PB3": "SWO",
    "PA5": "SCK", "PA6": "MISO", "PA7": "MOSI", "PA4": "CS", "PA8": "PWM1", "PA9": "TRIG", "PA10": "ECHO",
    "PF2": "NRST",
}  # fmt: skip
# What the KiCad symbol lists for the two serial pins.
LISTED = {"PA2": ["USART2_TX", "TIM2_CH3"], "PA3": ["USART2_RX", "TIM2_CH4"]}
HEADER = "Connector_PinHeader_2.54mm:PinHeader"
JST_SH = "Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal"


def pads(ref, nets, pitch=2.54, rows=1, at=(20, 20), angle=0, flip=False, smd=False, side="top"):
    """Pads as in the KiCad header footprints: with the pins running right, pin 2 lies above pin 1."""
    a, made = math.radians(angle), []
    for i, net in enumerate(nets):
        x, y = (i // rows) * pitch, (i % rows) * pitch * (1 if flip else -1)
        copper = "F.Cu" if side == "top" else "B.Cu"
        made.append(
            Pad(
                ref=ref, number=str(i + 1), net=net, width=1, height=1, rotation=-angle,
                x=at[0] + x * math.cos(a) - y * math.sin(a), y=at[1] + x * math.sin(a) + y * math.cos(a),
                layers=[copper] if smd else ["*.Cu"], drill=None if smd else 1.0,
            )
        )  # fmt: skip
    return made


def connector(ref, nets, footprint=HEADER, side="top"):
    pins = [Pin(number=str(i + 1), name=f"Pin_{i + 1}", net=n) for i, n in enumerate(nets)]
    return Part(
        ref=ref, value="Conn", lib_id="Connector:Conn", footprint=footprint, pins=pins,
        placement=Placement(x=20, y=20, side=side),
    )  # fmt: skip


def design(parts, copper):
    nets = {}
    for part in parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=part.ref, pin=pin.number))
    return Design(
        name="demo", format="kicad", source="demo.kicad_sch", parts=parts,
        nets=[Net(name=n, nodes=x) for n, x in nets.items()],
        board=Board(pads=copper) if copper is not None else None,
    )  # fmt: skip


def rest(vcc="+3V3"):
    """A controller on `vcc` with pull-ups on its I2C lines."""
    pins = [
        Pin(number="1", name="VDD", net=vcc, etype="power_in"),
        Pin(number="2", name="GND", net="GND", etype="power_in"),
        *(
            Pin(
                number=str(i + 3),
                name=k,
                net=v,
                etype="bidirectional",
                alternates=LISTED.get(k, []),
            )
            for i, (k, v) in enumerate(SIGNALS.items())
        ),
    ]
    pulls = [
        Part(ref=r, value="4k7", lib_id="Device:R", pins=[Pin(number="1", net=n), Pin(number="2", net=vcc)])
        for r, n in (("R1", "SCL"), ("R2", "SDA"))
    ]  # fmt: skip
    chip = Part(ref="U1", value="STM32G030K6T6", lib_id="MCU_ST_STM32G0:STM32G030K6Tx", pins=pins)
    return [chip, *pulls]


def power():
    """USB brings 5 V and a regulator makes 3.3 V from it."""
    usb = Part(
        ref="J1", value="USB_C", lib_id="Connector:USB_C_Receptacle",
        pins=[Pin(number="A4", name="VBUS", net="+5V"), Pin(number="A1", name="GND", net="GND")],
    )  # fmt: skip
    ldo = Part(
        ref="U9", value="AMS1117-3.3", lib_id="Regulator_Linear:AMS1117-3.3",
        pins=[
            Pin(number="1", name="GND", net="GND", etype="power_in"), Pin(number="2", name="VO", net="+3V3", etype="power_out"),
            Pin(number="3", name="VI", net="+5V", etype="power_in"),
        ],
    )  # fmt: skip
    return [usb, ldo]


def board(nets, vcc="+3V3", footprint=HEADER, side="top", **more):
    copper = pads("J3", nets, side=side, **more)
    return design([connector("J3", nets, footprint, side), *rest(vcc), *power()], copper)


def qwiic(nets, **more):
    return board(nets, footprint=JST_SH, pitch=1.0, smd=True, **more)
