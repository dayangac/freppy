import pytest
from mate_board import board, connector, design, pads, qwiic, rest

from freppy.features.mate.compare import Bench, fit
from freppy.features.mate.place import grid_of
from freppy.features.mate.things import BY_ID, ENTRIES, UNO, UNO_AT, typed
from freppy.models import Pad, Part, Pin

QWIIC = ["GND", "+3V3", "SDA", "SCL"]
CABLE = "GND, CTS, VCC 5V, TXD 3.3V, RXD, RTS"
FTDI = ["GND", None, "+5V", "RX", "TX", None]
PI = {
    2: "+5V", 4: "+5V", 3: "SDA", 5: "SCL", 8: "RX", 10: "TX", 19: "MOSI", 21: "MISO", 23: "SCK", 24: "CS",
    **dict.fromkeys((6, 9, 14, 20, 25, 30, 34, 39), "GND"),
}  # fmt: skip
PI_NETS = [PI.get(n) for n in range(1, 41)]


def held(made, thing, variant=None, **more):
    return fit(Bench(made, {}), "J3", thing, variant, **more)


def test_the_table_is_complete():
    assert len(BY_ID) == len(ENTRIES)
    for entry in ENTRIES:
        for variant in entry.variants:
            assert [int(p.number) for p in variant.pins] == list(range(1, len(variant.pins) + 1))
            assert variant.source and variant.read_on


def test_qwiic_fits_and_its_faults_are_named():
    assert held(qwiic(QWIIC), "qwiic", "qwiic").state == "yes"
    swapped = held(qwiic(["GND", "+3V3", "SCL", "SDA"]), "qwiic", "qwiic")
    assert swapped.state == "no"
    assert "SCL line" in swapped.headline
    short = held(qwiic(["+3V3", "GND", "SDA", "SCL"]), "qwiic", "qwiic")
    assert "is ground, but J3 pin 1 is the supply +3V3" in short.headline
    high = held(qwiic(["GND", "+5V", "SDA", "SCL"], vcc="+5V"), "qwiic", "qwiic")
    assert "5 V" in high.headline


def test_a_qwiic_plug_needs_its_own_connector():
    assert "2.54 mm apart" in held(board(QWIIC), "qwiic", "qwiic").headline


def test_variants_are_asked_for():
    found = held(board(["+3V3", "GND", "SCL", "SDA"], angle=90), "oled")
    assert (found.state, found.ask) == ("unknown", True)
    assert {t.variant: t.state for t in found.tried} == {"i2c": "yes", "spi": "no"}
    assert "if the print on yours reads VCC GND SCL SDA" in found.tried[0].headline


def test_serial_lines_must_cross():
    assert held(board(FTDI), typed(CABLE, gives=True)).state == "yes"
    straight = held(board(["GND", None, "+5V", "TX", "RX", None]), typed(CABLE, gives=True))
    assert straight.state == "no"
    assert "TX must meet RX" in straight.headline


def test_the_ground_side_of_a_servo_plug_is_asked_for():
    made = board(["GND", "+5V", "PWM1"])
    found = held(made, "servo")
    assert (found.state, found.ask) == ("unknown", True)
    assert [t.state for t in found.tried] == ["yes", "no"]
    middle = held(board(["+5V", "GND", "PWM1"]), "servo")
    assert middle.state == "no"


def test_similar_names_with_other_orders():
    """Ground and data change places on pin 2, and STEMMA counts the other way than STEMMA QT."""
    module = held(board(["+3V3", "GND", "PWM1"]), "dht")
    assert {t.variant: t.state for t in module.tried} == {"module": "yes", "bare": "no"}
    order = ["SCL", "SDA", "+3V3", "GND"]
    footprint = "Connector_JST:JST_PH_B4B-PH-K_1x04_P2.00mm_Vertical"
    assert held(board(order, footprint=footprint, pitch=2.0), "stemma4").state == "yes"
    assert held(board(order[::-1], footprint=footprint, pitch=2.0), "stemma4").state == "no"


def test_the_debug_plug_agrees_with_the_library():
    """The right side was read from the Conn_ARM_JTAG_SWD_10 symbol of KiCad 9; pin 7 is the key."""
    ours = [p.role for p in BY_ID["swd10"].variants[0].pins]
    assert ours == ["VREF", "SWDIO", "GND", "SWCLK", "GND", "SWO", "NC", "TDI", "GND", "RESET"]


def test_five_volt_signals_into_a_chip_at_three():
    found = held(board(FTDI), typed(CABLE.replace("3.3V", "5V"), gives=True))
    assert found.state == "no"
    assert "U1 pin" in found.headline


def test_turned_is_said_and_is_not_a_fit():
    found = held(board(FTDI[::-1]), typed(CABLE, gives=True))
    assert (found.state, found.tried[0].only) == ("no", "turned")
    assert "turned by 180 degrees" in found.headline


def test_unnamed_nets_are_not_guessed():
    made = design(
        [connector("J3", ["GND", "+3V3", "A", "B"])], pads("J3", ["GND", "+3V3", "A", "B"])
    )
    assert held(made, typed("GND, VCC 3.3V, SCL, SDA")).state == "unknown"


def test_unknown_supply_is_not_guessed():
    found = held(board(["GND", "VM", "PWM1"]), "servo")
    assert found.state != "yes"


def test_without_a_board_the_place_is_not_known():
    made = design([connector("J3", QWIIC), *rest()], None)
    assert held(made, typed("GND, VCC 3.3V, SDA, SCL")).state == "unknown"
    assert "only the pin numbers" in str(held(made, "qwiic", "qwiic").tried[0].reasons)


@pytest.mark.parametrize(
    ("side", "flip", "good"), [("bottom", False, "bottom"), ("top", True, "top")]
)
def test_raspberry_pi_sides(side, flip, good):
    made = board(PI_NETS, rows=2, side=side, flip=flip)
    assert held(made, "pi").state == "yes"
    other = "top" if good == "bottom" else "bottom"
    wrong = held(made, "pi", side=other)
    assert (wrong.state, wrong.tried[0].only) == ("no", good)
    assert held(board(PI_NETS, rows=2, side=other, flip=flip, smd=True), "pi").state == "no"
    # With legs through the board only a person can say on which side the socket goes.
    asked = held(board(PI_NETS, rows=2, side=other, flip=flip), "pi")
    assert (asked.state, asked.tried[0].only) == ("unknown", good)


def test_no_second_source_on_the_pi_supply():
    nets = ["+3V3", *PI_NETS[1:]]
    ldo = Part(
        ref="U2", value="AMS1117-3.3", lib_id="Regulator_Linear:AMS1117-3.3",
        pins=[Pin(number="1", name="GND", net="GND"), Pin(number="2", name="VO", net="+3V3", etype="power_out"), Pin(number="3", name="VI", net="+5V", etype="power_in")],
    )  # fmt: skip
    copper = pads("J3", nets, rows=2, side="bottom")
    found = held(design([connector("J3", nets, side="bottom"), *rest(), ldo], copper), "pi")
    assert found.state == "no"
    assert "U2 feeds +3V3 too" in found.headline


def uno(shift=0.0, reverse=False):
    nets = {
        "power": [None, None, "NRST", "+3V3", "+5V", "GND", "GND", None], "analog": [None] * 4 + ["SDA", "SCL"],
        "high": ["SCL", "SDA", None, "GND", "SCK", "MISO", "MOSI", "CS", None, None], "low": [None] * 6 + ["RX", "TX"],
    }  # fmt: skip
    parts, copper = rest("+5V"), []
    for i, (name, on) in enumerate(nets.items()):
        ref = "J3" if name == "low" else f"J{i + 10}"
        x, y = UNO_AT[name]
        if name == "analog":
            x += shift
        if reverse and name == "low":
            on, x, angle = on[::-1], x + 2.54 * 7, 180
        else:
            angle = 0
        parts.append(connector(ref, on))
        copper += pads(ref, on, at=(100 + x, 50 + y), angle=angle)
    copper += [
        Pad(ref="H1", number="", x=115.24, y=52.54, width=3.2, height=3.2, drill=3.2, plated=False)
    ]
    return design(parts, copper)


def test_uno_sockets_are_told_apart_by_place():
    assert sum(len(p) for p in UNO.values()) == 32
    found = held(uno(), "uno")
    assert (found.state, found.tried[0].variant) == ("yes", "low")
    assert "1 of 4 mounting holes" in str(found.tried[0].reasons)
    # Place decides, not from which end the pins are counted.
    assert held(uno(reverse=True), "uno").state == "yes"
    assert "1.0 mm away from the analog socket" in held(uno(shift=1.0), "uno").headline


def test_typed_orders():
    entry = typed("1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA")
    assert [(p.role, p.low) for p in entry.variants[0].pins] == [
        ("GND", None), ("VCC", 3.3), ("SCL", None), ("SDA", None),
    ]  # fmt: skip
    assert held(board(["GND", "+3V3", "SCL", "SDA"]), entry).state == "yes"
    assert held(board(["GND", "+5V", "SCL", "SDA"]), entry).state == "no"
    window = typed("VCC 3-5V; GND; 5V").variants[0].pins
    assert [(p.role, p.low, p.high) for p in window][::2] == [("VCC", 3, 5), ("VCC", 5, 5)]
    assert typed("GND, 3V3", gives=True).variants[0].pins[1].gives == 3.3


@pytest.mark.parametrize("text", ["", "GND", "1 GND, 1 VCC", "1 GND, 3 VCC", "x" * 3000])
def test_bad_orders_are_refused(text):
    with pytest.raises(ValueError):
        typed(text)


def test_grid_of_turned_and_staggered_pads():
    for angle in (0, 30, 90, 180, 270):
        made = board(["GND"] * 10, rows=2, angle=angle)
        grid = grid_of(made.board, made.part("J3"))
        assert (grid.rows, grid.columns, grid.hand) == (2, 5, -1)
        assert [grid.at[r, c] for c in range(2) for r in range(2)] == ["1", "2", "3", "4"]
    made = board(["GND"] * 4)
    for i, pad in enumerate(made.board.pads):
        pad.y += 3.3 * (i % 2)
    grid = grid_of(made.board, made.part("J3"))
    assert (grid.rows, grid.columns) == (1, 4)


def test_wrong_questions_are_refused():
    bench = Bench(board(QWIIC), {})
    for ref, thing, variant in (("J9", "oled", None), ("J3", "toaster", None), ("J3", "oled", "x")):
        with pytest.raises(ValueError):
            fit(bench, ref, thing, variant)
